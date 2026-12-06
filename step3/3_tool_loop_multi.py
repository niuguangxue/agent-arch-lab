# 工具调用循环：模型说要调工具 → 本地执行 → 结果喂回去 → 再来一轮，直到它不再要工具。
import json, os

from collections import Counter
from openai import OpenAI

MAX_STEPS = 5

WEATHER_DATA = {"北京": ("晴", "8-15℃"), "上海": ("晴", "0-10℃")}

def get_weather(city):
    if city not in WEATHER_DATA:
        return {"error": f"没有「{city}」的数据，目前支持：{'、'.join(WEATHER_DATA)}"}
    w, t = WEATHER_DATA[city]
    return {"city": city, "weather": w, "temp": t}

AQI_DATA = {"北京": 42, "上海": 68}

def get_air_quality(city):
    if city not in AQI_DATA:
        return {"error": f"没有「{city}」的空气质量数据，支持：{'、'.join(AQI_DATA)}"}
    return {"city": city, "aqi": AQI_DATA[city]}

# 名字 -> 真正的函数。模型只会给出名字，靠这张表才能找到函数本体
TOOLS = {"get_weather": get_weather, "get_air_quality": get_air_quality}

# 给模型看的说明书，告诉他我这里有什么工具
# 工具的名字、用途、参数。
TOOL_SPECS = [
    {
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
    },
    {
        "type": "function", #当前只有一个function一个有效值
        "function": {
            "name" : "get_air_quality",
            "description": "查询某个城市的空气质量",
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
    }
]

_SPEC = {s["function"]["name"]: s["function"] for s in TOOL_SPECS}

def run_tool(call):
    return json.dumps(_execute(call), ensure_ascii=False)

# 加下划线标明，这是内部实现，不要从外面调用
def _execute(call):
    name = call.function.name

    # 工具名不存在
    if name not in TOOLS:
        return {"error": f"工具 {name} 不存在，可用：{list(TOOLS)}"}

    # arguments 不是合法 JSON
    raw = call.function.arguments
    try:
        args = json.loads(raw)
    except json.JSONDecodeError as e:
        return {"error": f"arguments 不是合法 JSON：{e}；你发的是 {raw!r}"}

    # 解析出来了但不是对象
    if not isinstance(args, dict):
        return {"error": f"arguments 必须是 JSON 对象，收到 {type(args).__name__}"}

    # 参数校验：缺的、多的
    p = _SPEC[name]["parameters"]
    allowed = set(p.get("properties", {}))
    missing = [k for k in p.get("required", []) if k not in args]
    if missing:
        return {"error": f"缺少必填参数 {missing}；需要 {sorted(allowed)}"}
    extra = [k for k in args if k not in allowed]
    if extra:
        return {"error": f"多余参数 {extra}；只接受 {sorted(allowed)}"}

    try:
        return TOOLS[name](**args)
    except Exception as e:
        return {"error": f"工具 {name} 执行失败：{type(e).__name__}: {e}"}

def main():
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                    base_url="https://ark.cn-beijing.volces.com/api/v3")
    model = os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915")

    messages = [{"role": "user", "content": "北京和上海哪个更热？空气质量如何"}]

    # 循环调用工具
    seen = Counter()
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
            key = (call.function.name, call.function.arguments)
            seen[key] += 1
            if seen[key] > 2:
                result = json.dumps({"error": f"相同参数已调用 {call.function.name} 超过 2 次，"
                                            f"结果不会变，请换参数或直接回答"}, ensure_ascii=False)
            else:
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
