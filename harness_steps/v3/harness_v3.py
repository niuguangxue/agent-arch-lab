#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3 · 抽出工具层：注册、参数校验、错误三分类，且"绝不抛给循环"

相对 v2 的改动：
  1. 裸 dict 换成 ToolRegistry + ToolSpec
  2. 三个异常类：TransientError / InvalidArg / FatalError
  3. call() 把所有异常转成 {ok, value, error_type, error_msg}，循环层永远看不到异常

为什么现在做？
  工具到第 3 个时，"参数漏传、工具名拼错、内部抛异常"三件事必然反复出现。
  现在做成本为零；等循环写复杂了再回来加，改造要翻倍。

三分类的用处（v7 会兑现）：
  transient → 可重试（网络抖动、超时、限流）
  invalid   → 不重试，让模型自己换参数
  fatal     → 不重试，直接收尾

运行：python3 harness_v3.py
对应真实模块：tools.py
"""
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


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


# ============ 错误三分类 ============
class ToolError(Exception):
    kind = "fatal"


class TransientError(ToolError):
    kind = "transient"


class InvalidArg(ToolError):
    kind = "invalid"


class FatalError(ToolError):
    kind = "fatal"


@dataclass
class ToolSpec:
    name: str
    fn: Callable[..., Any]
    schema: Dict[str, Any] = field(default_factory=dict)


# ============ 本步的新东西：注册中心 ============
class ToolRegistry:
    def __init__(self):
        self._tools: Dict[str, ToolSpec] = {}

    def register(self, name: str, fn: Callable[..., Any], schema: Optional[Dict[str, Any]] = None):
        if name in self._tools:
            raise ValueError(f"duplicate tool: {name}")
        self._tools[name] = ToolSpec(name, fn, schema or {})

    def names(self) -> List[str]:
        return sorted(self._tools)

    def call(self, name: str, args: Dict[str, Any]) -> dict:
        """返回结构化结果，绝不向上抛异常。这是本步的契约。"""
        spec = self._tools.get(name)
        if spec is None:
            return {"ok": False, "value": None, "error_type": "fatal",
                    "error_msg": f"unknown tool: {name}"}

        missing = [k for k in spec.schema if k not in args]
        if missing:
            return {"ok": False, "value": None, "error_type": "invalid",
                    "error_msg": "missing args: " + ",".join(missing)}

        try:
            value = spec.fn(**args)
            return {"ok": True, "value": value, "error_type": None, "error_msg": ""}
        except ToolError as e:
            return {"ok": False, "value": None, "error_type": e.kind, "error_msg": str(e)}
        except (TimeoutError, ConnectionError, OSError) as e:
            return {"ok": False, "value": None, "error_type": "transient", "error_msg": str(e)}
        except (KeyError, TypeError) as e:
            return {"ok": False, "value": None, "error_type": "invalid", "error_msg": str(e)}
        except Exception as e:                      # 兜底：未知异常一律按 fatal
            return {"ok": False, "value": None, "error_type": "fatal", "error_msg": repr(e)}


# ============ 工具实现 ============
PRICE = {"土豆": 3.5, "白菜": 2.0}


def get_price(item: str) -> dict:
    if item not in PRICE:
        raise FatalError(f"没有 {item} 的价格")
    return {"item": item, "unit_price": PRICE[item]}


def calc(expression: str) -> dict:
    allowed = set("0123456789.+-*/() ")
    if not set(expression) <= allowed:
        raise InvalidArg("表达式含非法字符")
    try:
        return {"result": eval(expression, {"__builtins__": {}}, {})}
    except ZeroDivisionError as e:
        raise InvalidArg(f"算不出来: {e}")


def flaky_fetch(url: str) -> dict:
    raise TransientError("模拟网络抖动，503")


REG = ToolRegistry()
REG.register("get_price", get_price, {"item": "str"})
REG.register("calc", calc, {"expression": "str"})
REG.register("fetch", flaky_fetch, {"url": "str"})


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
        tracer.start(goal=task, max_steps=max_steps, tools=REG.names())

    for step in range(1, max_steps + 1):
        out = scripted_llm(history)
        if "text" in out:
            print(f"[{step}] 最终答复：{out['text']}")
            if tracer:
                tracer.step(idx=step, kind="final", answer=out["text"])
                tracer.end(ok=True, stop_reason="done", steps=step)
            return out["text"]
        for c in out["tool_calls"]:
            res = REG.call(c["name"], c["arguments"])
            print(f"[{step}] {c['name']}({c['arguments']}) -> "
                  f"ok={res['ok']} type={res['error_type']} value={res['value']}")
            shown = res["value"] if res["ok"] else {"error_type": res["error_type"],
                                                    "error_msg": res["error_msg"]}
            if tracer:
                tracer.step(idx=step, kind="tool", tool=c["name"],
                            args=c["arguments"], observation=shown)
            history.append({"role": "tool", "name": c["name"],
                            "content": json.dumps(shown, ensure_ascii=False)})

    if tracer:
        tracer.end(ok=False, stop_reason="budget_steps", steps=max_steps)
    print(f"[!] 走了 {max_steps} 步还没完成")
    return None


def demo_error_taxonomy():
    print("\n--- 五种失败，循环层一次都没崩 ---")
    cases = [
        ("工具名拼错", "get_prise", {"item": "土豆"}),
        ("参数漏传", "get_price", {}),
        ("参数多给", "get_price", {"item": "土豆", "extra": 1}),
        ("业务失败", "get_price", {"item": "西红柿"}),
        ("网络抖动", "fetch", {"url": "http://x"}),
    ]
    for label, name, args in cases:
        r = REG.call(name, args)
        print(f"{label:<6} → ok={r['ok']!s:<5} type={r['error_type']!s:<9} {r['error_msg']}")


if __name__ == "__main__":
    tracer = Tracer("traces/v3_run.jsonl", task_id="demo-v3")
    print("--- 正常任务 ---")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", tracer=tracer)
    tracer.close()
    print(f"     trace 已写入 {tracer.path}")
    demo_error_taxonomy()
