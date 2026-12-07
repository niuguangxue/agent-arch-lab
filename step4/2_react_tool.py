"""
ReAct 完整版：真工具、真解析、真兜底。

和 1_react_basic.py 的区别：
  - 两个工具，参数真的传进函数
  - 解析容忍中英文冒号、多余引号括号
  - 工具报错 / 格式跑偏 / 无限循环，三种情况都兜住
  - 结束打印轮数和 token，方便和 3_react_vs_native.py 对照
"""

import os
import re

from openai import OpenAI

MODEL = os.getenv("ARK_MODEL", "doubao-seed-2-1-pro-260915")
MAX_STEPS = 6
MAX_UNKNOWN = 2

def get_weather(city: str) -> str:
    data = {"北京": "晴，8-15℃", "上海": "晴，0-10℃", "广州": "多云，18-25℃"}
    return data.get(city, f"查不到 {city} 的天气")


def get_air_quality(city: str) -> str:
    data = {"北京": "42（优）", "上海": "68（良）", "广州": "55（良）"}
    return data.get(city, f"查不到 {city} 的空气质量")

TOOLS = {
    "get_weather": get_weather,
    "get_air_quality": get_air_quality,
}

SYSTEM = """你使用 ReAct 方式工作：先思考，再决定动作，每次只输出一步，然后停下等 Observation。

可用动作：
  get_weather(city)      查询城市天气
  get_air_quality(city)  查询城市空气质量

输出格式只有两种：

【要调用工具】
Thought: 你的思考
Action: 动作名
Action Input: 参数值

【可以回答】
Thought: 你的思考
Final Answer: 最终答案

硬性规则：
1. 一次只输出一个 Action，绝不连续写两个。
2. 绝不能自己写 Observation，那是系统负责的。
3. Action Input 只写参数值本身：不要 JSON、不要引号、不要括号。
4. 拿到 Observation 后先判断够不够，不够就再调一次工具。

示例：
用户：成都适合户外运动吗？
Thought: 需要成都的天气和空气质量
Action: get_weather
Action Input: 成都
（系统返回：Observation: 查不到 成都 的天气）
Thought: 成都查不到，改用北京演示完整流程
Action: get_weather
Action Input: 北京
（系统返回：Observation: 晴，8-15℃）
Thought: 天气有了，再查空气质量
Action: get_air_quality
Action Input: 北京
（系统返回：Observation: 42（优））
Thought: 晴、8-15℃、空气优，适合户外
Final Answer: 北京今天适合户外运动。
"""

PROMPT = "北京和广州，明天哪个更适合户外活动？温度和空气质量都要考虑。"

ACTION_RE = re.compile(r"Action\s*[:：]\s*([A-Za-z_]\w*)", re.I)
INPUT_RE = re.compile(r"Action\s*Input\s*[:：]\s*([^\n]+)", re.I)
FINAL_RE = re.compile(r"Final\s*Answer\s*[:：]\s*([\s\S]+)", re.I)


# 模型爱往参数两边加的装饰字符
DECOR = "`'\"“”‘’()（）[]【】{}。.，,：: \t"

def clean_arg(raw: str) -> str:
    """把参数两边的引号、反引号、括号、句号一层层剥掉。"""
    s = raw.strip()
    # 万一模型写成 {"city": "北京"}，先把值抠出来
    if s.startswith("{"):
        m = re.search(r"[:：]\s*[\"'“”]?([^\"'“”,}]+)", s)
        if m:
            s = m.group(1)
    # 循环剥，因为装饰可能叠了好几层，比如 “广州”。 或 （北京）。
    while True:
        stripped = s.strip(DECOR)
        if stripped == s:
            return s
        s = stripped

def parse(text: str):
    """返回 ("final", 答案) / ("action", (名字, 参数)) / ("unknown", 原文)。"""
    m = FINAL_RE.search(text)
    if m:
        return "final", m.group(1).strip()

    action = ACTION_RE.search(text)
    arg = INPUT_RE.search(text)
    if action and arg:
        return "action", (action.group(1), clean_arg(arg.group(1)))

    return "unknown", text

def run_tool(name: str, arg: str) -> str:
    fn = TOOLS.get(name)
    if fn is None:
        return f"没有 {name} 这个动作，可用：{', '.join(TOOLS)}"
    try:
        return str(fn(arg))
    except Exception as e:
        return f"动作执行失败：{type(e).__name__}: {e}"

def main():
    client = OpenAI(
        api_key=os.environ["DOUBAO_API_KEY"],
        base_url="https://ark.cn-beijing.volces.com/api/v3",
    )

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": PROMPT},
    ]

    unknown = 0
    total_tokens = 0

    for step in range(1, MAX_STEPS + 1):
        resp = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            # 同上：堵死模型自己编 Observation 的路
            stop=["Observation:"],
            extra_body={"thinking": {"type": "disabled"}},
        )
        if resp.usage:
            total_tokens += resp.usage.total_tokens

        text = resp.choices[0].message.content or ""
        print(f"\n--- 第 {step} 步 ---\n{text.strip()}")
        messages.append({"role": "assistant", "content": text})

        kind, payload = parse(text)

        if kind == "final":
            print(f"\n=== 最终答案 ===\n{payload}")
            print(f"[轮数 {step}，总 token {total_tokens}]")
            return

        if kind == "action":
            name, arg = payload
            obs = run_tool(name, arg)
            print(f"Observation: {obs}")
            messages.append({"role": "user", "content": f"Observation: {obs}"})
            unknown = 0
            continue

        # 走到这里说明模型没按格式输出，给一次纠正机会
        unknown += 1
        print(f"[格式没对上，第 {unknown} 次]")
        messages.append({
            "role": "user",
            "content": "你刚才的输出不符合格式。请严格按 Thought/Action/Action Input 或 Thought/Final Answer 输出。",
        })
        if unknown >= MAX_UNKNOWN:
            print("\n[连续格式错误，中断]")
            return
    print(f"\n[达到最大轮数 {MAX_STEPS}，中断]")
    print(f"[总 token {total_tokens}]")

if __name__ == "__main__":
    main()
