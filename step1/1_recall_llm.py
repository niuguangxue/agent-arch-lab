
# LLM 本身没有记忆
import os
from openai import OpenAI


if __name__ == "__main__":
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                        base_url="https://ark.cn-beijing.volces.com/api/v3")

    messages = []
    # 输入 /exit 退出

    while True:
        user_input = input("你> ").strip()
        if not user_input:
            continue
        if user_input in ("/exit"):
            break

        # 1. 先把这句话追加进历史
        messages.append({"role":"user","content":user_input})

        # 2. 带着完整历史发请求，而不是只发当前这一句
        resp = client.chat.completions.create(
            model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
            messages=messages,
        )
        reply = resp.choices[0].message.content

         # 3. 模型说过的话也要存进历史，否则下一轮它不记得自己刚答了什么
        messages.append({"role":"assistant","content":reply})

        print("-" * 40 + str(resp.usage))
        print(reply)
