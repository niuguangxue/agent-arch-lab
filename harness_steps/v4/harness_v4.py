#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v4 · 换掉"无限 append"的上下文：三层结构

相对 v3 的改动：
  1. 新增 ContextAssembler ：facts / summaries / observations 三层
  2. 循环不再往 history 里 append 所有东西，而是"提炼后"写进三层
  3. 模型每轮读的是 ctx.build() 拼出来的一段文本，不是原始历史

为什么现在做？
  跑到第 8 步左右，模型开始忘记原始目标——它被前面十几条工具结果埋住了。
  这是玩具版和能用版差距最大的一层。

三条铁律：
  · 目标 + 约束永远在最前，永不淘汰
  · 成功的工具结果 → 一句话进 facts，长期复用、自动去重
  · 最近 4 条观察原样保留，更早的压成一行摘要（最多 5 条）

运行：python3 harness_v4.py
对应真实模块：context.py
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
        """绝不抛异常给循环层——这条契约在 v4 之后也一直有效。"""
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
    allowed = set("0123456789.+-*/() ")
    if not set(expression) <= allowed:
        raise InvalidArg("表达式含非法字符")
    return {"result": eval(expression, {"__builtins__": {}}, {})}


REG = ToolRegistry()
REG.register("get_price", get_price, {"item": "str"})
REG.register("calc", calc, {"expression": "str"})


# ============ 本步的新东西：上下文装配器 ============
class ContextAssembler:
    def __init__(self, system: str, goal: str, constraints=None):
        self.system = system
        self.goal = goal
        self.constraints = list(constraints or []) # 用户给的硬约束
        self.facts = []          # 结构化事实：成功结果，去重，不淘汰
        self.summaries = []      # 旧观察压成的一行，最多 5 条
        self.observations = []   # 最近 4 条原文

    def add_fact(self, text: str):
        text = text.strip()                         # 两端多余的空白去掉
        if text and text not in self.facts:      # 自动去重
            self.facts.append(text)

    def add_observation(self, text: str, keep: int = 4):
        text = text.strip()
        if not text:
            return
        if len(self.observations) >= keep:
            self.summarize(self.observations.pop(0))
        self.observations.append(text)

    def summarize(self, text: str):
        one = " ".join(text.split())
        if len(one) > 80:
            one = one[:77] + "..."
        self.summaries.append("早前：" + one)
        self.summaries = self.summaries[-5:]

    def build(self, max_chars: int = 4000) -> str:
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
        # 超长时先丢最旧的摘要，绝不丢目标与约束
        while len(text) > max_chars and self.summaries:
            self.summaries.pop(0)
            text = self._render(head)
        if len(text) > max_chars:
            text = text[: max_chars - 12] + "...[已截断]"
        return text

    def _render(self, head) -> str:
        body = []
        if self.summaries:
            body.append("[摘要] " + " / ".join(self.summaries))
        if self.observations:
            body.append("[最近观察]\n" + "\n".join(
                f"{i + 1}. {o}" for i, o in enumerate(self.observations)))
        return "\n\n".join(head + body)


# ============ 模型现在读 ctx，不读 history ============
def scripted_llm(ctx: ContextAssembler):
    n = len(ctx.facts)
    if n == 0:
        return {"tool_calls": [
            {"name": "get_price", "arguments": {"item": "土豆"}},
            {"name": "get_price", "arguments": {"item": "白菜"}},
        ]}
    if n == 2:
        return {"tool_calls": [
            {"name": "calc", "arguments": {"expression": "3.5*3+2.0*2"}},
        ]}
    return {"text": "合计 14.5 元"}


def run(goal: str, max_steps: int = 5, tracer: Tracer = None):
    ctx = ContextAssembler(
        system="你是执行任务的 Agent。工具优先，少猜。",
        goal=goal,
        constraints=["只允许用已注册的工具", "金额保留两位小数"],
    )
    if tracer:
        tracer.start(goal=goal, constraints=ctx.constraints)

    for step in range(1, max_steps + 1):
        prompt = ctx.build()                 # ← 每轮重新拼，不是累积
        out = scripted_llm(ctx)

        if "text" in out:
            print(f"[{step}] 最终答复：{out['text']}")
            print(f"       prompt 长度 {len(prompt)} 字符")
            if tracer:
                tracer.step(idx=step, kind="final", answer=out["text"],
                            prompt_chars=len(prompt))
                tracer.end(ok=True, stop_reason="done", steps=step,
                           facts=len(ctx.facts))
            return out["text"]

        for c in out["tool_calls"]:
            res = REG.call(c["name"], c["arguments"])
            shown = res["value"] if res["ok"] else {"error_type": res["error_type"],
                                                    "error_msg": res["error_msg"]}
            if res["ok"]:
                # ↓ 成功的进 facts（长期），失败的进 observations（短期）
                ctx.add_fact(f"{c['name']}({c['arguments']}) → {res['value']}")
            else:
                ctx.add_observation(f"{c['name']} 失败（{res['error_type']}）：{res['error_msg']}")
            print(f"[{step}] {c['name']}({c['arguments']}) -> {shown}")
            if tracer:
                tracer.step(idx=step, kind="tool", tool=c["name"],
                            args=c["arguments"], observation=shown,
                            ok=res["ok"], error_type=res["error_type"])

    if tracer:
        tracer.end(ok=False, stop_reason="budget_steps", steps=max_steps,
                   facts=len(ctx.facts))
    print(f"[!] {max_steps} 步没完成")
    return None


def demo_shrink():
    """20 条失败观察灌进去，看目标还在不在第一屏。"""
    print("\n--- 灌 20 条噪声，看截图长度 ---")
    ctx = ContextAssembler("你是 Agent。", "把 A 目录下所有 csv 合成一个文件",
                           ["不得覆盖原文件"])
    for i in range(20):
        ctx.add_observation(f"第 {i} 次尝试读取文件失败：权限被拒绝 (EPERM)")
    text = ctx.build()
    print(f"最终 prompt {len(text)} 字符，摘要 {len(ctx.summaries)} 条，"
          f"观察 {len(ctx.observations)} 条")
    print("前 120 字：")
    print(text[:120].replace("\n", " | "))


def demo_error_no_crash():
    """继承自 v3：错误被转成结构化结果，循环层永远看不到异常。"""
    print("\n--- 继承自 v3：错误仍然是结构化的 ---")
    for label, name, args in [
        ("工具名拼错", "get_prise", {"item": "土豆"}),
        ("参数漏传", "get_price", {}),
        ("业务失败", "get_price", {"item": "西红柿"}),
    ]:
        r = REG.call(name, args)
        print(f"  {label:<6} → ok={r['ok']} type={r['error_type']} {r['error_msg']}")


if __name__ == "__main__":
    tracer = Tracer("traces/v4_run.jsonl", task_id="demo-v4")
    run("土豆 3 斤、白菜 2 斤，一共多少钱？", tracer=tracer)
    tracer.close()
    print(f"     trace 已写入 {tracer.path}")
    demo_shrink()
    demo_error_no_crash()
