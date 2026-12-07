"""
同一个问题，两种跑法，量化对比。

  A. 经典 ReAct：纯文本协议，自己写正则解析
  B. 原生 tool calling：结构化 tool_calls，API 帮你校验

跑完看三个数字：轮数、token、耗时。
同样的工具、同样的问题，差别全在"协议"上。
"""

import json
import os
import re
import time

from openai import OpenAI

MODEL = os.getenv("ARK_MODEL", "doubao-seed-2-1-pro-260915")
MAX_STEPS = 6
QUESTION = "北京和广州，明天哪个更适合户外活动？温度和空气质量都要考虑。"

# ---------------- 工具：两条路共用 ----------------
def get_weather(city: str) -> str:
    data = {"北京": "晴，8-15℃", "上海": "晴，0-10℃", "广州": "多云，18-25℃"}
    return data.get(city, f"查不到 {city} 的天气")


def get_air_quality(city: str) -> str:
    data = {"北京": "42（优）", "上海": "68（良）", "广州": "55（良）"}
    return data.get(city, f"查不到 {city} 的空气质量")

TOOLS = {"get_weather": get_weather, "get_air_quality": get_air_quality}

# 原生 tool calling 需要的 schema，手写
TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "查询城市天气",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "城市名，如北京"}},
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_air_quality",
            "description": "查询城市空气质量",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "城市名，如北京"}},
                "required": ["city"],
            },
        },
    },
]

# ---------------- A：经典 ReAct ----------------
REACT_SYSTEM = """你使用 ReAct 方式，每次只输出一步然后停止等 Observation。

可用动作：
  get_weather(city)
  get_air_quality(city)

要调工具就输出：
Thought: 你的思考
Action: 动作名
Action Input: 参数值

能回答就输出：
Thought: 你的思考
Final Answer: 答案

规则：一次只写一个 Action；绝不自己写 Observation；Action Input 只写参数值。
"""

ACTION_RE = re.compile(r"Action\s*[:：]\s*([A-Za-z_]\w*)", re.I)
INPUT_RE = re.compile(r"Action\s*Input\s*[:：]\s*([^\n]+)", re.I)
FINAL_RE = re.compile(r"Final\s*Answer\s*[:：]\s*([\s\S]+)", re.I)


DECOR = "`'\"“”‘’()（）[]【】{}。.，,：: \t"

def clean_arg(raw: str) -> str:
    s = raw.strip()
    while True:
        stripped = s.strip(DECOR)
        if stripped == s:
            return s
        s = stripped


def react_parse(text):
    m = FINAL_RE.search(text)
    if m:
        return "final", m.group(1).strip()
    a, b = ACTION_RE.search(text), INPUT_RE.search(text)
    if a and b:
        return "action", (a.group(1), clean_arg(b.group(1)))
    return "unknown", text

def run_react(client):
    messages = [
        {"role": "system", "content": REACT_SYSTEM},
        {"role": "user", "content": QUESTION},
    ]
    tokens, t0 = 0, time.time()

    for step in range(1, MAX_STEPS + 1):
        resp = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            stop=["Observation:"],
            extra_body={"thinking": {"type": "disabled"}},
        )
        tokens += resp.usage.total_tokens
        text = resp.choices[0].message.content or ""
        messages.append({"role": "assistant", "content": text})

        kind, payload = react_parse(text)
        if kind == "final":
            return payload, step, tokens, time.time() - t0
        if kind == "action":
            name, arg = payload
            fn = TOOLS.get(name)
            obs = fn(arg) if fn else f"没有 {name} 这个动作"
            messages.append({"role": "user", "content": f"Observation: {obs}"})
            continue
        return f"[格式错误] {text.strip()[:60]}", step, tokens, time.time() - t0

    return "[超轮数]", MAX_STEPS, tokens, time.time() - t0


def run_native(client):
    messages = [
        {"role": "system", "content": "你是一个助手，需要数据时调用工具，信息够了再回答。"},
        {"role": "user", "content": QUESTION},
    ]
    tokens, t0 = 0, time.time()

    for step in range(1, MAX_STEPS + 1):
        resp = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOL_SPECS,
            extra_body={"thinking": {"type": "disabled"}},
        )

        tokens += resp.usage.total_tokens
        msg = resp.choices[0].message

        if not msg.tool_calls:
            return (msg.content or "").strip(), step, tokens, time.time() - t0

        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
        })
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            fn = TOOLS.get(tc.function.name)
            city = args.get("city", "")
            obs = fn(city) if fn and city else f"调用失败：{tc.function.name}({args})"
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": obs,
            })

    return "[超轮数]", MAX_STEPS, tokens, time.time() - t0


def main():
    client = OpenAI(
        api_key=os.environ["DOUBAO_API_KEY"],
        base_url="https://ark.cn-beijing.volces.com/api/v3",
    )

    print(f"问题：{QUESTION}\n")

    print("跑 A：经典 ReAct ...")
    a = run_react(client)
    print("跑 B：原生 tool calling ...")
    b = run_native(client)

    print("\n" + "=" * 58)
    print(f"{'':14}{'轮数':>8}{'token':>10}{'耗时':>10}")
    print("-" * 58)
    print(f"{'经典 ReAct':12}{a[1]:>10}{a[2]:>10}{a[3]:>9.1f}s")
    print(f"{'原生 tool':12}{b[1]:>10}{b[2]:>10}{b[3]:>9.1f}s")
    print("=" * 58)

    print(f"\nA 答案：{a[0]}")
    print(f"\nB 答案：{b[0]}")


if __name__ == "__main__":
    main()
