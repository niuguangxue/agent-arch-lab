
import os
from openai import OpenAI


if __name__ == "__main__":
    # 方舟兼容 OpenAI 协议，只需换 base_url；Key 从环境变量读，不写死在代码里
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                        base_url="https://ark.cn-beijing.volces.com/api/v3")

    # 第 1 次：messages 只有本轮问题，这就是本次请求的全部上下文
    msg = client.chat.completions.create(
            model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
            messages=[{"role":"user","content":"who are you?"}],
        )
    print("-" * 40)
    print(msg.choices[0].message.content)

    # 第 2 次：全新一次请求，没带历史，模型不知道上一条问了什么
    msg = client.chat.completions.create(
            model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
            messages=[{"role":"user","content":"你是我的健身教练"}],
        )
    print("-" * 40)
    print(msg.choices[0].message.content)

    # 第 3 次：同样独立，"你是谁"回忆不起前两轮
    msg = client.chat.completions.create(
            model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
            messages=[{"role":"user","content":"你是谁"}],
        )
    print("-" * 40)
    print(msg.choices[0].message.content)

    # 结论：三次调用互不记忆；要接上下文，得把历史消息 append 进 messages 再发

