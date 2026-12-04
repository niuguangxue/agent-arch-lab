import os
import json

from openai import OpenAI

api_key = os.environ.get("DOUBAO_API_KEY")
if not api_key:
    raise SystemExit("please set api_key")

client = OpenAI(
    api_key=api_key,
    base_url="https://ark.cn-beijing.volces.com/api/v3",
)

def get_weather(city):
    return {"city":city, "weather":"晴", "temp":"8-15℃"}

tools = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "查询天气",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}]

messages = [{"role": "user", "content": "北京天气怎么样？"}]


model = os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915")
#第一次调用
resp = client.chat.completions.create(
    model=model,
    messages=messages,
    tools=tools,
)

msg = resp.choices[0].message
print("模型想调：", msg.tool_calls[0].function)

# 本地执行，把结果塞回对话
call = msg.tool_calls[0]
args = json.loads(call.function.arguments)
result = get_weather(args["city"])


messages.append(msg)                                            # 助手那条要带上
messages.append({
    "role": "tool",
    "tool_call_id": call.id,
    "content": json.dumps(result, ensure_ascii=False),
})

# 第二次：模型读到工具结果，给出最终回答
resp = client.chat.completions.create(
    model="doubao-seed-2-1-pro-260915", messages=messages, tools=tools
)

print(resp.choices[0].message.content)


