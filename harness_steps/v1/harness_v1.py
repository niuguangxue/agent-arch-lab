#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1 · 最小闭环：一个 while 循环 + 一张工具表 + 步数上限

这一步只求证明"地基能跑"，故意什么都不加固。下面每一条都是后面要补的：
  · 工具抛异常 → 整个循环崩掉        （v3 修）
  · 没有 trace → 出问题只能肉眼看      （v2 修）
  · history 只增不减 → 跑久了失控      （v4 修）
  · 只有 max_steps 一个约束 → 会烧钱   （v5 修）
  · 模型说"完成"就算完成 → 没人验收     （v6 修）
  · 同一个坏调用无限重试 → 死循环       （v7 修）

运行：python3 harness_v1.py
对应真实模块：无。全部塞在一个文件里。
"""
import json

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


def scripted_llm(history):
    """假模型，按剧本走。接真模型时只换这一个函数，循环不动。"""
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


def run(task: str, max_steps: int = 4):
    history = [{"role": "user", "content": task}]
    for step in range(1, max_steps + 1):
        out = scripted_llm(history)
        if "text" in out:
            print(f"[{step}] 最终答复：{out['text']}")
            return out["text"]
        for c in out["tool_calls"]:
            tool = TOOLS.get(c["name"])
            if tool is None:
                result = {"error": f"未知工具 {c['name']}"}
            else:
                # ↓ 注意这里没有 try/except：工具一抛，整个循环就被炸穿
                # tool["fn"] 是函数本身
                # **c["arguments"]把字典拆成关键字参数， c["arguments"]例如 {"item": "土豆"}
                # ** 是关键。它把字典里的每个键值对，变成一次 “名字 = 值” 的参数传进去。所以这行等价于：
                # result = get_price(item="土豆")
                result = tool["fn"](**c["arguments"])
            print(f"[{step}] {c['name']}({c['arguments']}) -> {result}")
            history.append({"role": "tool", "name": c["name"],
                            "content": json.dumps(result, ensure_ascii=False)})
    print(f"[!] 走了 {max_steps} 步还没完成")
    return None


def demo_crash():
    print("\n--- 反例：工具参数给错，看看会怎样 ---")
    try:
        result = TOOLS["get_price"]["fn"](item_wrong="土豆")   # 故意传错参数名
        print(result)
    except TypeError as e:
        print(f"💥 循环被工具异常炸穿：{type(e).__name__}: {e}")


if __name__ == "__main__":
    print("--- 正常任务 ---")
    run("土豆 3 斤、白菜 4 斤，一共多少钱？")
    demo_crash()
