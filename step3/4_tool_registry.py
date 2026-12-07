# 和 3_tool_loop_multi.py 功能完全一样，唯一的区别：新增工具时不用再手抄 20 行 JSON。
# 装饰器 @tool 从函数签名自动生成 schema，同时注册进 TOOLS 和 TOOL_SPECS。
import inspect, json, os

from collections import Counter
from openai import OpenAI

MAX_STEPS = 5

# 注册表：这张表和说明书，都由下面的 @tool 自动填
TOOLS, TOOL_SPECS = {}, []

# Python 类型名 -> JSON Schema 类型名
_TYPE = {"str": "string", "int": "integer", "float": "number", "bool": "boolean"}

# 签名只能给出参数名"city"，给不了"如北京"这种提示，所以参数描述单独一张表
ARGS_DESC = {
    ("get_weather", "city"): "城市名，如北京",
    ("get_air_quality", "city"): "城市名，如北京",
}


def tool(fn):
    """把函数注册成工具：生成说明书 + 塞进 TOOLS。"""
    props, required = {}, []
    for pname, p in inspect.signature(fn).parameters.items():
        # 没写类型注解时默认当字符串，避免 AttributeError
        py_type = _TYPE.get(getattr(p.annotation, "__name__", "str"), "string")
        props[pname] = {
            "type": py_type,
            "description": ARGS_DESC.get((fn.__name__, pname), pname),
        }
        if p.default is inspect.Parameter.empty:   # 没默认值 = 必填
            required.append(pname)

    # docstring 第一行当工具描述
    desc = (fn.__doc__ or fn.__name__).strip().split("\n")[0]

    TOOL_SPECS.append({"type": "function", "function": {
        "name": fn.__name__,
        "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required},
    }})
    TOOLS[fn.__name__] = fn
    return fn


WEATHER_DATA = {"北京": ("晴", "8-15℃"), "上海": ("晴", "0-10℃")}
AQI_DATA = {"北京": 42, "上海": 68}


@tool
def get_weather(city: str) -> dict:
    """查询某个城市的天气"""
    if city not in WEATHER_DATA:
        return {"error": f"没有「{city}」的数据，目前支持：{'、'.join(WEATHER_DATA)}"}
    w, t = WEATHER_DATA[city]
    return {"city": city, "weather": w, "temp": t}


@tool
def get_air_quality(city: str) -> dict:
    """查询某个城市的空气质量"""
    if city not in AQI_DATA:
        return {"error": f"没有「{city}」的空气质量数据，支持：{'、'.join(AQI_DATA)}"}
    return {"city": city, "aqi": AQI_DATA[city]}


# 必须在上面两个 @tool 都执行完之后才算，否则会漏掉工具（快照问题）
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

    seen = Counter()
    for step in range(1, MAX_STEPS + 1):
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOL_SPECS,
        )
        msg = resp.choices[0].message

        # 1. 先把助手这条存进历史。它带着 tool_calls，是"我要调工具"的凭证
        messages.append(msg.model_dump(exclude_none=True))

        # 2. 没有 tool_calls 就是收尾
        if not msg.tool_calls:
            print(f"[第{step}步] 不再调工具，收尾（历史 {len(messages)} 条）")
            print(msg.content)
            return

        print(f"[第{step}步] 模型要调 {len(msg.tool_calls)} 个工具（历史 {len(messages)} 条）")

        # 3. 有几个执行几个，回填同样条数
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

    print(f"[兜底] 转了 {MAX_STEPS} 步还没收尾，未完成，退出")


if __name__ == "__main__":
    main()
