import os
import re
import json

from openai import OpenAI

MODEL = os.getenv("ARK_MODEL", "doubao-seed-2-1-pro-260915")
MAX_STEPS = 10

FACTS = {
    "北京": {"温度": "晴，8-15度"},
    "上海": {"温度": "晴，9-20度"},
}

PROMPT = "北京和上海，哪个更暖和？只比较温度。"
SYSTEM = """
你在解决问题时，必须严格按下面的格式输出，每次只写一步。
可用动作只有一个：
  lookup(键名)  —— 查询一条事实

需要信息时，输出这三行然后立刻停止：

Thought: 你的思考
Action: lookup
Action Input: 键名

信息够了时，输出:
Thought: 你的思考
Final Answer: 最终答案

示例:
用户：地球和火星，谁离太阳更远？
Thought: 我需要两者的日距，先查火星
Action: lookup
Action Input: 火星日距
（系统返回：Observation: 1.52 AU）
Thought: 再查地球
Action: lookup
Action Input: 地球日距
（系统返回：Observation: 1.00 AU）
Thought: 1.52 大于 1.00，火星更远
Final Answer: 火星离太阳更远。
"""

# 正则都写成容错版：中英文冒号都认，参数后面带标点也能抠出来
ACTION_RE = re.compile(r"Action\s*[:：]\s*([A-Za-z_]\w*)")
INPUT_RE = re.compile(r"Action\s*Input\s*[:：]\s*([^\n]+)")
FINAL_RE = re.compile(r"Final\s*Answer\s*[:：]\s*([\s\S]+)")


def parse(text):
    """返回 (kind, payload)，kind 是 final / action / unknown。"""
    m = FINAL_RE.search(text)
    if m:
        return "final", m.group(1).strip()

    action = ACTION_RE.search(text)
    arg = INPUT_RE.search(text)
    if action and arg:
        raw = arg.group(1).strip().strip("。.`'\"“”‘’")
        return "action", (action.group(1), raw)

    return "unknown", text

def main():
    client = OpenAI(
        api_key=os.environ["DOUBAO_API_KEY"],
        base_url="https://ark.cn-beijing.volces.com/api/v3",
    )

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": PROMPT},
    ]

    for step in range(1, MAX_STEPS + 1):
        print(json.dumps(messages, ensure_ascii=False, indent=2))
        resp = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            # 关键：模型一写出 Observation 就截断，防止它自己编观察结果
            stop=["Observation:"],
            extra_body={"thinking": {"type":"disabled"}},
        )

        text = resp.choices[0].message.content or ""
        print(f"\n--- 第 {step} 步 ---\n{text.strip()}")

        messages.append({"role": "assistant", "content": text})
        kind, payload = parse(text)

        if kind == "final":
            print(f"\n=== 最终答案 ===\n{payload}")
            return

        if kind == "action":
            name,key = payload
            if name != "lookup":
                obs = f"没有名为{name}的动作"
            else:
                obs = FACTS.get(key, f"没有 {key} 这条记录。可用键：{'、'.join(FACTS)}")
            print(f"Observation: {obs}")
            # Observation 本质就是一条伪装成 user 的消息，模型分不清真假
            messages.append({"role": "user", "content": f"Observation: {obs}"})
            continue

        print("\n[模型没按格式输出，中断]")
        return

    print("\n[达到最大轮数，中断]")

if __name__ == "__main__":
    main()
