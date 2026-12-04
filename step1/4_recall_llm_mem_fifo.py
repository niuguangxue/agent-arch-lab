
# 固定容量队列 + FIFO 淘汰。历史是一个 queue，满了就把队头弹出去，队尾进新的。
# 让对话能无限进行下去，同时让成本、延迟、质量都停在可预期的范围内—— 而不是随着聊天变长一起失控。
import json, os, pathlib

from openai import OpenAI

# 存放会话文件
SAVE = pathlib.Path(__file__).parent / "data" / "session.json"
# 最大保留轮数
MAX_MESSAGES = 12

def save():
    SAVE.parent.mkdir(exist_ok=True)
    tmp = SAVE.with_suffix(".tmp")
    tmp.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SAVE)

if __name__ == "__main__":
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                        base_url="https://ark.cn-beijing.volces.com/api/v3")

    if SAVE.exists():
        try:
            messages = json.loads(SAVE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            messages = []
    else:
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

        # 裁剪
        while len(messages) > MAX_MESSAGES:
            del messages[:2] #切掉最早的一问一答

        # 2. 带着完整历史发请求，而不是只发当前这一句
        resp = client.chat.completions.create(
            model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
            messages=messages,
            stream=True,
            stream_options={"include_usage": True},
        )

        # 流失下，需要新的读操作
        reply = ""
        usage = None
        for chunk in resp:
            if chunk.usage: #最后一块才带usage
                usage = chunk.usage
            if not chunk.choices:
                continue;

            delta = chunk.choices[0].delta.content
            if delta:
                reply += delta
                print(delta, end="", flush=True)    # 不换行、立即刷屏
        print() # 补一个换行

         # 3. 模型说过的话也要存进历史，否则下一轮它不记得自己刚答了什么
        messages.append({"role":"assistant","content":reply})


        # 4. 保存会话信息
        save()
        print("-" * 40)
        if usage:
            print(f"[tokens] prompt={usage.prompt_tokens} completion={usage.completion_tokens} total={usage.total_tokens}")

        #print(reply)
