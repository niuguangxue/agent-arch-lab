#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 · 收尾：两道防死循环的闸 + 失败也得说人话

相对 v6 的改动：
  1. ToolRegistry 加失败计数：同名同参失败 2 次 → repeated_failure
  2. transient 错误原地重试，最多 2 次，且重试也计费
  3. 主循环加 seen 计数：同一个"成功"调用重复 3 次 → 判 looping
  4. 未完成时调 closing_message：说清 为什么停 / 做到哪 / 下一步怎么办

两道闸管两件事，别混：
  repeated_failure  → 一直在错（同名同参失败）
  seen >= max_loops → 一直在对但没用（在原地打转，健康的死循环）

运行：python3 harness_v7.py
对应真实模块：tools.py 的 repeated_failure + loop.py 的 seen 判定 + reasons.py
"""
import json
import os
import time


# ============ 从 v2 继承：trace 一旦加上就不该丢 ============
class Tracer:
    def __init__(self, path: str, task_id: str = ""):
        self.path = path
        self.task_id = task_id
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._fh = open(path, "w", encoding="utf-8")
        self._t0 = time.monotonic()

    def _write(self, event, **fields):
        self._fh.write(json.dumps({"t": round(time.monotonic() - self._t0, 3),
                                   "event": event, "task_id": self.task_id,
                                   **fields}, ensure_ascii=False) + "\n")
        self._fh.flush()

    def start(self, **p):
        self._write("run_start", **p)

    def step(self, **p):
        self._write("step", **p)

    def end(self, **p):
        self._write("run_end", **p)

    def close(self):
        self._fh.close()

PRICE = {"土豆": 3.5, "白菜": 2.0}


def get_price(item: str) -> dict:
    return {"item": item, "unit_price": PRICE[item]}


def calc(expression: str) -> dict:
    return {"result": eval(expression, {"__builtins__": {}}, {})}


def flaky_fetch(url: str) -> dict:
    raise TransientError("模拟网络抖动，503")


# ============ 错误三分类 + 注册中心（带失败计数）============
class ToolError(Exception):
    kind = "fatal"


class TransientError(ToolError):
    kind = "transient"


class InvalidArg(ToolError):
    kind = "invalid"


class FatalError(ToolError):
    kind = "fatal"


class ToolRegistry:
    def __init__(self):
        self._tools = {}
        self._fail_count = {}

    def register(self, name, fn, schema=None):
        self._tools[name] = {"fn": fn, "schema": schema or {}}

    @staticmethod
    def _key(name, args):
        return name + "|" + "&".join(f"{k}={args[k]!r}" for k in sorted(args))

    def call(self, name, args):
        """绝不抛异常给循环层。"""
        tool = self._tools.get(name)
        if tool is None:
            return {"ok": False, "value": None, "error_type": "fatal",
                    "error_msg": f"unknown tool: {name}"}
        missing = [k for k in tool["schema"] if k not in args]
        if missing:
            return {"ok": False, "value": None, "error_type": "invalid",
                    "error_msg": "missing args: " + ",".join(missing)}
        key = self._key(name, args)
        try:
            value = tool["fn"](**args)
            res = {"ok": True, "value": value, "error_type": None, "error_msg": ""}
            self._fail_count.pop(key, None)
        except ToolError as e:
            res = {"ok": False, "value": None, "error_type": e.kind, "error_msg": str(e)}
        except (TimeoutError, ConnectionError, OSError) as e:
            res = {"ok": False, "value": None, "error_type": "transient", "error_msg": str(e)}
        except Exception as e:
            res = {"ok": False, "value": None, "error_type": "fatal", "error_msg": repr(e)}
        if not res["ok"]:
            self._fail_count[key] = self._fail_count.get(key, 0) + 1
        return res

    def repeated_failure(self, name, args, limit=2) -> bool:
        return self._fail_count.get(self._key(name, args), 0) >= limit


REG = ToolRegistry()
REG.register("get_price", get_price, {"item": "str"})
REG.register("calc", calc, {"expression": "str"})
REG.register("fetch", flaky_fetch, {"url": "str"})


# ============ 收尾话术 ============
STOP_TEXT = {
    "budget_steps": "步数预算耗尽", "budget_tokens": "token 预算耗尽",
    "budget_time": "时间预算耗尽", "fatal": "工具执行致命失败",
    "looping": "同一动作重复触发死循环保护",
    "verify_failed": "答案连续未通过验收", "no_action": "模型没有产出任何动作",
}
HINTS = {
    "fatal": "检查权限与资源是否可用，修好后重跑",
    "looping": "换策略或补上下文，别让它原地重试",
    "verify_failed": "对照验收条件修正答案",
    "budget_steps": "把任务拆小，或调高 max_steps",
    "budget_tokens": "精简上下文，或调高 max_tokens",
    "budget_time": "拆分长任务，或排查外部依赖超时",
}


def closing_message(reason, facts=(), steps=0, tokens=0, detail="", hint=""):
    why = STOP_TEXT.get(reason, reason) #reason去查表，查不到的话reason key的值就是value
    head = f"未完成：{why}" + (f"（{detail}）" if detail else "")
    done = "；".join(list(facts)[-3:]) if facts else "无"
    tail = f"已完成 {len(facts)} 项：{done}；已走 {steps} 步 / {tokens} tokens"
    if hint:
        tail += f"；建议：{hint}"
    return head + "。" + tail + "。"


# ============ 其余骨架 ============
class StopCondition:
    def check(self, answer, ctx) -> bool:
        raise NotImplementedError


class AnswerEquals(StopCondition):
    name = "answer_equals"

    def __init__(self, expected):
        self.expected = str(expected).strip()

    def check(self, answer, ctx):
        return answer is not None and str(answer).strip().strip("。. ") == self.expected


class Budget:
    def __init__(self, max_steps=12, max_tokens=8000, max_seconds=120.0):
        self.max_steps, self.max_tokens, self.max_seconds = max_steps, max_tokens, max_seconds
        self.start = time.monotonic()
        self.steps = self.tokens = 0

    def tick(self):
        self.steps += 1

    def charge(self, n):
        self.tokens += max(0, int(n))

    def exhausted(self):
        if self.steps >= self.max_steps:
            return "budget_steps"
        if self.tokens >= self.max_tokens:
            return "budget_tokens"
        if time.monotonic() - self.start >= self.max_seconds:
            return "budget_time"
        return None


def est_tokens(text):
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk + max(1, (len(text) - cjk) // 4)


class ContextAssembler:
    def __init__(self, system, goal, constraints=None):
        self.system, self.goal = system, goal
        self.constraints = list(constraints or [])
        self.facts, self.summaries, self.observations = [], [], []

    def add_fact(self, text):
        if text and text not in self.facts:
            self.facts.append(text)

    def add_observation(self, text, keep=4):
        if len(self.observations) >= keep:
            self.summaries.append("早前：" + " ".join(self.observations.pop(0).split())[:80])
            self.summaries = self.summaries[-5:]
        self.observations.append(text)

    def build(self, max_chars=4000):
        head = [self.system, f"[目标] {self.goal}"]
        if self.constraints:
            head.append("[约束] " + "；".join(self.constraints))
        head.append("[已完成] " + ("；".join(self.facts) if self.facts else "无"))
        body = []
        if self.summaries:
            body.append("[摘要] " + " / ".join(self.summaries))
        if self.observations:
            body.append("[最近观察]\n" + "\n".join(
                f"{i + 1}. {o}" for i, o in enumerate(self.observations)))
        text = "\n\n".join(head + body)
        return text[:max_chars - 12] + "...[已截断]" if len(text) > max_chars else text


# ============ 三个假模型 ============
def normal_llm(ctx):
    n = len(ctx.facts)
    if n == 0:
        return {"tool_calls": [{"name": "get_price", "arguments": {"item": "土豆"}}]}
    if n == 1:
        return {"tool_calls": [{"name": "get_price", "arguments": {"item": "白菜"}}]}
    if n == 2:
        return {"tool_calls": [{"name": "calc", "arguments": {"expression": "3.5*3+2.0*2"}}]}
    return {"text": "14.5"}


def looping_llm(ctx):
    # 一直成功地原地打转，永远不会收敛
    return {"tool_calls": [{"name": "get_price", "arguments": {"item": "土豆"}}]}


def flaky_llm(ctx):
    return {"tool_calls": [{"name": "fetch", "arguments": {"url": "http://api"}}]}


# ============ 主循环（v7 完整版）============
def run(goal, llm, conditions, budget=None,
        max_verify_fails=2, max_loops=3, max_transient_retries=2,
        tracer: Tracer = None):
    budget = budget or Budget()
    ctx = ContextAssembler("你是执行任务的 Agent。工具优先，少猜。", goal)
    seen, verify_fails, stop_reason, answer = {}, 0, "", None
    if tracer:
        tracer.start(goal=goal, conditions=[getattr(c, "name", "cond") for c in conditions])

    while True:
        reason = budget.exhausted()
        if reason:
            stop_reason = reason
            break

        prompt = ctx.build()
        out = llm(ctx)
        budget.tick()
        budget.charge(est_tokens(prompt))

        if "text" in out:
            answer = out["text"]
            ok = answer is not None and all(c.check(answer, ctx) for c in conditions)
            if tracer:
                tracer.step(idx=budget.steps, kind="final", answer=answer, verified=ok)
            if ok:
                stop_reason, answer = "done", answer
                break
            verify_fails += 1
            ctx.add_observation(f"答案未通过验收：{answer}")
            if verify_fails > max_verify_fails:
                stop_reason = "verify_failed"
                break
            continue

        for c in out["tool_calls"]:
            name, args = c["name"], c["arguments"]
            res = REG.call(name, args)
            attempts = 0
            # 闸一：transient 原地重试，重试也计费
            while (not res["ok"] and res["error_type"] == "transient"
                   and attempts < max_transient_retries):
                attempts += 1
                budget.charge(40)
                res = REG.call(name, args)
            print(f"   {name}({args}) -> ok={res['ok']} "
                  f"type={res['error_type']} {res['value'] if res['ok'] else res['error_msg']}"
                  + (f"（重试×{attempts}）" if attempts else ""))
            if tracer:
                tracer.step(idx=budget.steps, kind="tool", tool=name, args=args,
                            ok=res["ok"], error_type=res["error_type"],
                            retries=attempts,
                            observation=res["value"] if res["ok"] else res["error_msg"])

            if res["ok"]:
                ctx.add_fact(f"{name}({args}) → {res['value']}")
            else:
                ctx.add_observation(f"{name} 失败（{res['error_type']}）：{res['error_msg']}")
                # 闸二（错的那种）：致命 或 同名同参失败够次数 → 停
                if res["error_type"] == "fatal" or REG.repeated_failure(name, args):
                    stop_reason = "fatal"
                    break

            key = f"{name}|{args}"
            seen[key] = seen.get(key, 0) + 1
            # 闸二（对的那种）：同一成功调用重复太多 → 判打转
            if seen[key] >= max_loops and res["ok"]:
                stop_reason = "looping"
                break
        if stop_reason in ("fatal", "looping"):
            break

    print(f"   → stop_reason = {stop_reason}")
    if tracer:
        tracer.end(ok=(stop_reason == "done"), stop_reason=stop_reason,
                   steps=budget.steps, tokens=budget.tokens, facts=len(ctx.facts))
    if stop_reason == "done":
        return answer
    last_err = ctx.observations[-1] if ctx.observations else ""
    print("   " + closing_message(stop_reason, facts=ctx.facts,
                                  steps=budget.steps, tokens=budget.tokens,
                                  hint=HINTS.get(stop_reason, "")))
    return None


if __name__ == "__main__":
    print("--- 场景 1：正常跑完 ---")
    t1 = Tracer("traces/v7_done.jsonl", "v7-done")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", normal_llm, [AnswerEquals("14.5")], tracer=t1)
    t1.close()

    print("\n--- 场景 2：工具一直 transient 失败 → 重试后仍失败 → fatal ---")
    t2 = Tracer("traces/v7_fatal.jsonl", "v7-fatal")
    run("拉取远端数据并汇总", flaky_llm, [AnswerEquals("ok")], tracer=t2)
    t2.close()

    print("\n--- 场景 3：模型原地打转（一直成功但没有进展）→ looping ---")
    t3 = Tracer("traces/v7_looping.jsonl", "v7-looping")
    run("查一下土豆的价", looping_llm, [AnswerEquals("3.5")],
        Budget(max_steps=20), tracer=t3)
    t3.close()

    print("\n三份 trace 都在 traces/ 下")
