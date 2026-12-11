#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2 · 加 trace：让运行变成可回放的事件流

相对 v1 的改动只有两处：
  1. 新增 Tracer 类（JSONL 追加写入）
  2. run() 在三个位置写事件：run_start / step / run_end

为什么这一步要排在工具层之前？
  因为后面所有排障（上下文丢目标、模型打转、重试策略）都得靠 trace 还原现场。
  没有可观测性就动手改架构，等于闭眼开车。

运行：python3 harness_v2.py
产物：traces/v2_run.jsonl（可 cat 逐行看，也可用 read_trace 读回来）
对应真实模块：trace.py
"""
import json
import os
import time

PRICE = {"土豆": 3.5, "白菜": 2.0}


def get_price(item: str) -> dict:
    if item not in PRICE:
        return {"error": f"没有 {item} 的价格"}
    return {"item": item, "unit_price": PRICE[item]}


def calc(expression: str) -> dict:
    allowed = set("0123456789.+-*/() ")
    if not set(expression) <= allowed:
        return {"error": "表达式含非法字符"}
    return {"result": eval(expression, {"__builtins__": {}}, {})}


TOOLS = {
    "get_price": {"fn": get_price, "desc": "查商品单价"},
    "calc": {"fn": calc, "desc": "计算算术表达式"},
}


# ============ 本步唯一的新东西：Tracer ============
class Tracer:
    """一次运行一个文件，一行一个事件，天然可回放。"""

    def __init__(self, path: str, task_id: str = ""):
        self.path = path
        self.task_id = task_id
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._fh = open(path, "w", encoding="utf-8")
        self._t0 = time.monotonic()

    def _write(self, event: str, **fields):
        rec = {"t": round(time.monotonic() - self._t0, 3),
               "event": event, "task_id": self.task_id, **fields}
        self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._fh.flush()          # 崩溃前的最后一步也能留下来

    def start(self, **payload):
        self._write("run_start", **payload)

    def step(self, **payload):
        self._write("step", **payload)

    def end(self, **payload):
        self._write("run_end", **payload)

    def close(self):
        self._fh.close()


def scripted_llm(history):
    seen = [m for m in history if m["role"] == "tool"]
    if not seen:
        return {"tool_calls": [
            {"name": "get_price", "arguments": {"item": "土豆"}},
            {"name": "get_price", "arguments": {"item": "白菜"}},
        ]}
    if len(seen) == 2:
        return {"tool_calls": [
            {"name": "calc", "arguments": {"expression": "3.5*3+2.0*2"}},
        ]}
    return {"text": "合计 14.5 元"}


def run(task: str, max_steps: int = 4, tracer: Tracer = None):
    history = [{"role": "user", "content": task}]
    if tracer:
        tracer.start(goal=task, max_steps=max_steps)

    for step in range(1, max_steps + 1):
        out = scripted_llm(history)
        if "text" in out:
            print(f"[{step}] 最终答复：{out['text']}")
            if tracer:
                tracer.step(idx=step, kind="final", answer=out["text"])
                tracer.end(ok=True, stop_reason="done", steps=step)
            return out["text"]

        for c in out["tool_calls"]:
            tool = TOOLS.get(c["name"])
            result = tool["fn"](**c["arguments"]) if tool else {"error": "未知工具"}
            print(f"[{step}] {c['name']}({c['arguments']}) -> {result}")
            if tracer:
                tracer.step(idx=step, kind="tool", tool=c["name"],
                            args=c["arguments"], observation=result)
            history.append({"role": "tool", "name": c["name"],
                            "content": json.dumps(result, ensure_ascii=False)})

    if tracer:
        tracer.end(ok=False, stop_reason="budget_steps", steps=max_steps)
    print(f"[!] 走了 {max_steps} 步还没完成")
    return None


def show_trace(path: str, n: int = 6):
    print(f"\n--- trace 前 {n} 行（{path}）---")
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i >= n:
                break
            print(line.rstrip())


if __name__ == "__main__":
    tracer = Tracer("traces/v2_run.jsonl", task_id="demo-v2")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", tracer=tracer)
    tracer.close()
    show_trace(tracer.path)
