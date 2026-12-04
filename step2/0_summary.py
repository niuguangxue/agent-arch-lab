
# 摘要压缩：历史满了不直接丢，先压成一段摘要再丢
import json, os, pathlib

from openai import OpenAI

# 存放会话文件
SAVE = pathlib.Path(__file__).parent / "data" / "session_summary.json"
MAX_MESSAGES = 12           # 窗口内最多保留12条（6轮回答）
SUMMARY_MAX_CHARS = 80      # 摘要最大字符，约束摘要长度，超了截断
SUMMARY_MIN_CHARS = 20      # 内容太少就不值当的调模型

def load():
    """返回(messages, summary). 兼容两种格式：旧的纯属组、新的{summary,messages}."""
    if not SAVE.exists():
        return [], ""
    try:
        obj = json.loads(SAVE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return [], ""

    if isinstance(obj, list): # 旧格式：只有消息数组
        return obj, ""
    if isinstance(obj, dict):
        return obj.get("messages", []), obj.get("summary","")
    return [], ""

def save(messages, summary):
    SAVE.parent.mkdir(exist_ok=True)
    tmp = SAVE.with_suffix(".tmp")
    data = {"summary": summary, "messages": messages}
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, SAVE)       # 原子替换，写一半断电也不会毁掉旧文件

SUMMARY_PROMPT = (
    "你是对话摘要器。把【已有摘要】和【新增对话】合并成一段新摘要。规则：\n"
    "1. 只保留事实：用户的身份、偏好、已确认的信息、未完成的事项；\n"
    "2. 删掉寒暄、语气词、重复内容；\n"
    "3. 用「- 键：值」的条目式输出，一条一行；\n"
    "4. 总长度不超过 " + str(SUMMARY_MAX_CHARS) + " 字。"
)

def summarize(client, model, old_summary, dropped):
    """把被裁掉的几条并进旧摘要，返回（新摘要，usage）；失败抛异常"""
    text = "\n".join(f"{m['role']}: {m['content']}" for m in dropped)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": f"【已有摘要】\n{old_summary or '（空）'}\n\n【新增对话】\n{text}"},
            ],
        max_tokens=120,
    )

    new_summary = resp.choices[0].message.content.strip()
    new_summary =  new_summary[:SUMMARY_MAX_CHARS]
    return new_summary, resp.usage

def trim(client, model, messages, summary):
    """裁剪到 MAX_MESSAGES 以内，每裁一对就先并进摘要。返回 (messages, summary, 摘要总用量)。"""
    total_usage = None
    while len(messages) > MAX_MESSAGES:
        dropped = messages[:2]                    # 先取出来，别急着删
        try:
            if sum(len(m["content"]) for m in dropped) >= SUMMARY_MIN_CHARS:
                summary, u = summarize(client, model, summary, dropped)
                total_usage = u             # 这一轮可能裁多次，只记最后一次够看了
        except Exception as e:
            # 摘要失败就不裁了：宁可窗口暂时超一点，也不要把历史弄丢
            print(f"\n[摘要失败，本轮不裁剪] {e}")
            break
        del messages[:2]                          # 摘要成功（或内容太短跳过）才删
    return messages, summary, total_usage

def build_context(summary, messages):
    """摘要放最前面，原文在后面。摘要为空时不拼 system。"""
    if not summary:
        return messages
    return [{"role": "system", "content": f"此前对话的要点：\n{summary}"}] + messages

if __name__ == "__main__":
    client = OpenAI(api_key=os.environ["DOUBAO_API_KEY"],
                        base_url="https://ark.cn-beijing.volces.com/api/v3")

    model = os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915")

    messages, summary = load()

    while True:
        user_input = input("你> ").strip()
        if not user_input:
            continue
        if user_input in ("/exit"):
            break

        # 1. 先把这句话追加进历史
        messages.append({"role":"user","content":user_input})

        # 2. 满了酒吧最早的几对对话压进摘要，然后再删
        messages, summary, summary_usage = trim(client, model, messages, summary)

        # 3. 把摘要和最近的历史一起发给模型
        context = build_context(summary, messages)
        resp = client.chat.completions.create(
            model=model,
            messages=context,
            stream=True,
            stream_options={"include_usage": True},
        )

        # 流式下，需要新的读操作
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
        save(messages, summary)

        print("-" * 40)
        if usage:
            print(f"[tokens] prompt={usage.prompt_tokens} completion={usage.completion_tokens} total={usage.total_tokens}")
        if summary_usage:
            print(f"[摘要] total={summary_usage.total_tokens}（这一轮多花的钱）")
