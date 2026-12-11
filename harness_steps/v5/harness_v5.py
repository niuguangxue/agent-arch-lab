#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v5 · 加预算：步数管发散、token 管成本、墙钟管卡死

相对 v4 的改动：
  1. 新增 Budget 类，三种上限
  2. 循环每轮先查 exhausted()，再行动；每次调用立刻 charge()

为什么必须三种、不能只上一种：
  只限步数 → 一步就能烧光预算（比如一次超长上下文）
  只限 token → 每步都很小但步数无穷，时间拖死
  只限时间 → 跑得飞快的循环照样烧钱

注意 exhausted() 的返回顺序是固定的——顺序固定是为了可断言、可测试。

运行：python3 harness_v5.py
对应真实模块：budget.py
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


# ============ 本步的新东西：预算 ============
class Budget:
    def __init__(self, max_steps: int = 12, max_tokens: int = 8000,
                 max_seconds: float = 120.0):
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.max_seconds = max_seconds
        self.start = time.monotonic()
        self.steps = 0
        self.tokens = 0

    def tick(self):
        self.steps += 1

    def charge(self, n: int):
        self.tokens += max(0, int(n))

    def elapsed(self) -> float:
        return time.monotonic() - self.start

    def snapshot(self) -> dict:
        return {"steps": self.steps, "max_steps": self.max_steps,
                "tokens": self.tokens, "max_tokens": self.max_tokens,
                "seconds": round(self.elapsed(), 2), "max_seconds": self.max_seconds}

    def exhausted(self):
        if self.steps >= self.max_steps:
            return "budget_steps"
        if self.tokens >= self.max_tokens:
            return "budget_tokens"
        if self.elapsed() >= self.max_seconds:
            return "budget_time"
        return None


def est_tokens(text: str) -> int:
    """粗估：中文按字符，英文按 4 字符 1 token。宁可高估。"""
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
            self.summarize(self.observations.pop(0))
        self.observations.append(text)

    def summarize(self, text):
        one = " ".join(text.split())[:80]
        self.summaries.append("早前：" + one)
        self.summaries = self.summaries[-5:]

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
    n = len(ctx.facts)
    if n == 0:
        return {"tool_calls": [
            {"name": "get_price", "arguments": {"item": "土豆"}},
        ]}
    if n == 1:
        return {"tool_calls": [
            {"name": "get_price", "arguments": {"item": "白菜"}},
        ]}
    if n == 2:
        return {"tool_calls": [
            {"name": "calc", "arguments": {"expression": "3.5*3+2.0*2"}},
        ]}
    return {"text": "合计 14.5 元"}


def run(goal: str, budget: Budget, tracer: Tracer = None):
    ctx = ContextAssembler("你是执行任务的 Agent。工具优先，少猜。", goal)
    if tracer:
        tracer.start(goal=goal, budget=budget.snapshot())

    while True:
        reason = budget.exhausted()          # ← 每轮先查预算
        if reason:
            print(f"[!] 停下：{reason}（已走 {budget.steps} 步 / "
                  f"{budget.tokens} tokens / {budget.elapsed():.2f}s）")
            if tracer:
                tracer.end(ok=False, stop_reason=reason, **budget.snapshot())
            return None

        prompt = ctx.build()
        out = scripted_llm(ctx)
        budget.tick()
        budget.charge(est_tokens(prompt))

        if "text" in out:
            print(f"   最终答复：{out['text']}")
            if tracer:
                tracer.step(idx=budget.steps, kind="final", answer=out["text"])
                tracer.end(ok=True, stop_reason="done", **budget.snapshot())
            return out["text"]

        for c in out["tool_calls"]:
            res = REG.call(c["name"], c["arguments"])
            shown = res["value"] if res["ok"] else {"error_type": res["error_type"],
                                                    "error_msg": res["error_msg"]}
            budget.charge(est_tokens(json.dumps(shown, ensure_ascii=False)))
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
    print("--- 预算充足，正常跑完 ---")
    t1 = Tracer("traces/v5_ok.jsonl", "v5-ok")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", Budget(), t1)
    t1.close()

    print("\n--- 只给 2 步，看它被步数掐断 ---")
    t2 = Tracer("traces/v5_budget_steps.jsonl", "v5-steps")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", Budget(max_steps=2), t2)
    t2.close()

    print("\n--- token 只给 10，看它被成本掐断 ---")
    t3 = Tracer("traces/v5_budget_tokens.jsonl", "v5-tokens")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", Budget(max_tokens=10), t3)
    t3.close()

    print(f"\n三份 trace 都在 traces/ 下")
