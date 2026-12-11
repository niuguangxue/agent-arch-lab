import json

# ---------- 1. 工具表：名字 -> (函数, 说明, 参数schema) ----------

def get_weather(city: str) -> dict:
    data = {"北京": ("晴", 8, 15), "上海": ("小雨", 12, 17)}
    if city not in data:
        return {"error": f"无 {city} 数据"}
    sky, lo, hi = data[city]
    return {"city": city, "sky": sky, "low": lo, "high": hi}

TOOLS = {
    "get_weather": {
        "fn": get_weather,
        "desc": "查询城市天气",
        "schema": {"type": "object",
                   "properties": {"city": {"type": "string"}},
                   "required": ["city"]},
    },
}

# ---------- 2. 模型：假模型按脚本走，真模型走 API ----------

def fake_llm(history):
    """第一次给工具调用，看到工具结果后给最终答复。"""
    if any(m.get("role") == "tool" for m in history):
        return {"text": "北京晴，8~15℃，适合跑步。"}
    return {"tool_calls": [{"name": "get_weather", "arguments": {"city": "北京"}}]}

def real_llm(history):
    import os
    from openai import OpenAI
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                    base_url="https://ark.cn-beijing.volces.com/api/v3")
    tools = [{"type": "function",
              "function": {"name": n, "description": t["desc"], "parameters": t["schema"]}}
             for n, t in TOOLS.items()]
    msg = client.chat.completions.create(
        model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
        messages=history, tools=tools,
    ).choices[0].message
    if msg.tool_calls:
        return {"tool_calls": [{"name": c.function.name,
                                "arguments": json.loads(c.function.arguments)} for c in msg.tool_calls]}
    return {"text": msg.content}

# ---------- 3. 主循环 + trace ----------

def run(task, llm=real_llm, max_steps=4):
    history = [{"role": "user", "content": task}]
    trace = []
    for step in range(1, max_steps + 1):
        out = llm(history)
        if "tool_calls" in out:
            trace.append({"step": step, "event": "tool_calls", "calls": out["tool_calls"]})
            for c in out["tool_calls"]:
                t = TOOLS.get(c["name"])
                if not t:
                    result = {"error": f"未知工具 {c['name']}"}
                else:
                    try:
                        result = t["fn"](**c["arguments"])
                    except Exception as e:
                        result = {"error": str(e)}
                trace.append({"step": step, "event": "tool_result",
                              "name": c["name"], "result": result})
                history.append({"role": "tool", "name": c["name"],
                                "content": json.dumps(result, ensure_ascii=False)})
        else:
            trace.append({"step": step, "event": "final", "text": out["text"]})
            return out["text"], trace
    trace.append({"step": max_steps, "event": "budget_exhausted"})
    return None, trace

if __name__ == "__main__":
    answer, trace = run("北京天气怎么样？")
    print("答案:", answer)
    print(json.dumps(trace, ensure_ascii=False, indent=1))
