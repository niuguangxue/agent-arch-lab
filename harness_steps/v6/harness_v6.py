#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v6 · 把"完成"的判定权从模型手里夺回来

相对 v5 的改动：
  1. 新增 StopCondition / AnswerEquals
  2. 模型给 final 只是"提出"一个答案，必须过 verify() 才算数
  3. 没过 → 把失败原因写进上下文 → 让它改 → 连错 max_verify_fails 次才放弃

这是从"能跑"到"能用"的分界线。
真实世界里对应的是：单测通过才算完成，文件存在才算完成，而不是模型说完成。

运行：python3 harness_v6.py
对应真实模块：loop.py 里的 StopCondition / Harness.verify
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

# ============ 从 v3 继承：工具层 + 错误三分类（不能丢）============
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

    def register(self, name, fn, schema=None):
        self._tools[name] = {"fn": fn, "schema": schema or {}}

    def names(self):
        return sorted(self._tools)

    def call(self, name, args):
        tool = self._tools.get(name)
        if tool is None:
            return {"ok": False, "value": None, "error_type": "fatal",
                    "error_msg": f"unknown tool: {name}"}
        missing = [k for k in tool["schema"] if k not in args]
        if missing:
            return {"ok": False, "value": None, "error_type": "invalid",
                    "error_msg": "missing args: " + ",".join(missing)}
        try:
            return {"ok": True, "value": tool["fn"](**args),
                    "error_type": None, "error_msg": ""}
        except ToolError as e:
            return {"ok": False, "value": None, "error_type": e.kind, "error_msg": str(e)}
        except (TimeoutError, ConnectionError, OSError) as e:
            return {"ok": False, "value": None, "error_type": "transient", "error_msg": str(e)}
        except (KeyError, TypeError) as e:
            return {"ok": False, "value": None, "error_type": "invalid", "error_msg": str(e)}
        except Exception as e:
            return {"ok": False, "value": None, "error_type": "fatal", "error_msg": repr(e)}


PRICE = {"土豆": 3.5, "白菜": 2.0}


def get_price(item: str) -> dict:
    if item not in PRICE:
        raise FatalError(f"没有 {item} 的价格")
    return {"item": item, "unit_price": PRICE[item]}


def calc(expression: str) -> dict:
    return {"result": eval(expression, {"__builtins__": {}}, {})}


REG = ToolRegistry()
REG.register("get_price", get_price, {"item": "str"})
REG.register("calc", calc, {"expression": "str"})


# ============ 本步的新东西：验收条件 ============
class StopCondition:
    name = "cond"

    def check(self, answer, ctx) -> bool:
        raise NotImplementedError


class AnswerEquals(StopCondition):
    name = "answer_equals"

    def __init__(self, expected: str):
        self.expected = str(expected).strip()
        self.name = "answer_equals"
    # 覆盖父类check
    def check(self, answer, ctx) -> bool:
        if answer is None:
            return False
        a = str(answer).strip()
        # 容忍「答案是 14.5」这类包装，但不做模糊匹配
        return a.strip("。. ") == self.expected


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


def scripted_llm(ctx):
    """第一次故意答错，被拦下后改正。"""
    failed_once = any("未通过验收" in o for o in ctx.observations + ctx.summaries)
    n = len(ctx.facts)
    if n == 0:
        return {"tool_calls": [{"name": "get_price", "arguments": {"item": "土豆"}}]}
    if n == 1:
        return {"tool_calls": [{"name": "get_price", "arguments": {"item": "白菜"}}]}
    if n == 2:
        return {"tool_calls": [{"name": "calc", "arguments": {"expression": "3.5*3+2.0*2"}}]}
    return {"text": "14.5" if failed_once else "15"}


def verify(answer, conditions, ctx) -> bool:
    if not conditions:
        return answer is not None
    return all(c.check(answer, ctx) for c in conditions)


def run(goal: str, conditions, budget=None, max_verify_fails=2, tracer: Tracer = None):
    budget = budget or Budget()
    ctx = ContextAssembler("你是执行任务的 Agent。工具优先，少猜。", goal)
    verify_fails = 0
    if tracer:
        tracer.start(goal=goal, conditions=[getattr(c, "name", "cond") for c in conditions])

    while True:
        reason = budget.exhausted()
        if reason:
            print(f"[!] 停下：{reason}")
            if tracer:
                tracer.end(ok=False, stop_reason=reason)
            return None

        prompt = ctx.build()
        out = scripted_llm(ctx)
        budget.tick()
        budget.charge(est_tokens(prompt))

        if "text" in out:
            answer = out["text"]
            if verify(answer, conditions, ctx):
                print(f"   ✅ 答案 {answer} 通过验收，结束")
                if tracer:
                    tracer.step(idx=budget.steps, kind="final", answer=answer, verified=True)
                    tracer.end(ok=True, stop_reason="done")
                return answer

            verify_fails += 1
            print(f"   ❌ 答案 {answer} 未通过验收（第 {verify_fails} 次）")
            if tracer:
                tracer.step(idx=budget.steps, kind="final", answer=answer,
                            verified=False, verify_fail=verify_fails)
            ctx.add_observation(f"答案未通过验收：{answer}")
            if verify_fails > max_verify_fails:
                print(f"[!] 连续 {verify_fails} 次没过，放弃")
                if tracer:
                    tracer.end(ok=False, stop_reason="verify_failed",
                               verify_fails=verify_fails)
                return answer
            continue

        for c in out["tool_calls"]:
            res = REG.call(c["name"], c["arguments"])
            shown = res["value"] if res["ok"] else {"error_type": res["error_type"],
                                                    "error_msg": res["error_msg"]}
            if res["ok"]:
                ctx.add_fact(f"{c['name']}({c['arguments']}) → {res['value']}")
            else:
                ctx.add_observation(f"{c['name']} 失败（{res['error_type']}）：{res['error_msg']}")
            print(f"   {c['name']}({c['arguments']}) -> {shown}")
            if tracer:
                tracer.step(idx=budget.steps, kind="tool", tool=c["name"],
                            args=c["arguments"], observation=shown,
                            ok=res["ok"], error_type=res["error_type"])


if __name__ == "__main__":
    print("--- 验收条件：答案必须精确等于 14.5 ---")
    t1 = Tracer("traces/v6_ok.jsonl", "v6-ok")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", [AnswerEquals("14.5")], tracer=t1)
    t1.close()

    print("\n--- 验收条件故意设错，看它连错几次后被放弃 ---")
    t2 = Tracer("traces/v6_verify_failed.jsonl", "v6-vf")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", [AnswerEquals("99")], tracer=t2)
    t2.close()
    print(f"\n两份 trace 都在 traces/ 下")
