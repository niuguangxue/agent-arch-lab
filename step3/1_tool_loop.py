# 工具调用循环：模型说要调工具 → 本地执行 → 结果喂回去 → 再来一轮，直到它不再要工具。
import json, os

from openai import OpenAI

MAX_STEPS = 5

def get_weather(city):
    if city == "北京":
        weather = "晴"
        temp = "8-15℃"
    elif city == "上海":
        weather = "晴"
        temp = "0-10℃"
    else:
        weather = None
        temp = None

    return {"city": city, "weather": weather, "temp": temp}

# 名字 -> 真正的函数。模型只会给出名字，靠这张表才能找到函数本体
TOOLS = {"get_weather": get_weather}

# 给模型看的说明书，告诉他我这里有什么工具
# 工具的名字、用途、参数。
TOOL_SPECS = [{
    "type": "function", #当前只有一个function一个有效值
    "function": {
        "name" : "get_weather",
        "description": "查询某个城市的天气",
        "parameters": {
            "type": "object",   # 也是固定的，只能是object
            "properties": {     # 参数清单
                "city": {
                    "type": "string",
                    "description": "城市名，如北京"
                }
            },
            "required": ["city"], #必须给
        }
    }
}]

def run_tool(call):
    name = call.function.name
    args = json.loads(call.function.arguments)
    return json.dumps(TOOLS[name](**args), ensure_ascii=False)

def main():
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                    base_url="https://ark.cn-beijing.volces.com/api/v3")
    model = os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915")

    messages = [{"role": "user", "content": "北京和上海哪个更热？"}]

    # 循环调用工具
    for step in range(1, MAX_STEPS + 1):
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOL_SPECS,
        )
        msg = resp.choices[0].message

        # 1. 先把助手这条存进历史。它带着tool_calls, 是我要调工具的凭证
        messages.append(msg.model_dump(exclude_none=True))

        # 2.没有tool_calls 就是收尾了，已经有结果了
        if not msg.tool_calls:
            print(f"[第{step}步] 不再调工具，收尾（历史 {len(messages)} 条）")
            print(msg.content)
            return

        print(f"[第{step}步] 模型要调 {len(msg.tool_calls)} 个工具（历史 {len(messages)} 条）")

        # 3. 可能要调用多个，全部执行、全部回填、一条都不漏
        for call in msg.tool_calls:
            result = run_tool(call)
            print(f"          {call.function.name}({call.function.arguments}) -> {result}")

            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": result,
            })

    # 完成MAX_STEPS还没收尾，就退出，别再继续了
    print(f"[兜底]转了 {MAX_STEPS} 步还没收尾，未完成，退出")

# 只有直接运行这个文件时，才执行 `main()`；如果这个文件被别的文件 import 进来，就不要自动运行
if __name__ == "__main__":
    main()
