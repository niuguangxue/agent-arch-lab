
# LLM 本身没有记忆
# 持久化会话信息，把messages落地到磁盘，每轮都落一次

import json, os, pathlib

from openai import OpenAI

# 存放会话文件
SAVE = pathlib.Path(__file__).parent / "data" / "session.json"

def save(messages):
    SAVE.parent.mkdir(exist_ok=True)
    tmp = SAVE.with_suffix(".tmp")
    tmp.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SAVE)

USAGE = pathlib.Path(__file__).parent / "data" / "usage.jsonl"
def log_usage(turn, usage, est_prompt, history_len):
    USAGE.parent.mkdir(exist_ok=True)
    row = {
        "turn": turn,
        "prompt": usage.prompt_tokens,
        "completion": usage.completion_tokens,
        "total": usage.total_tokens,
        "est_prompt": est_prompt,      # 你的估算 vs 真实，差多少
        "history": history_len,        # 这一轮带了几条消息
    }
    with USAGE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")

# 增加预算功能
# 预算， 事前检查+事后记账
class Budget:
    """对话预算：轮数、累计token、单词promto上限"""
    def __init__(self, max_requests=20, max_tokens=30000, max_prompt_tokens=3000):
        self.max_requests = max_requests
        self.max_tokens = max_tokens
        self.max_prompt_tokens = max_prompt_tokens
        self.requests = 0
        self.tokens = 0

    def charge(self, prompt=0, completion=0):
        """记账，注意：失败请求也要请求数量+1，否则重试能绕过轮数预算"""
        self.requests += 1
        self.tokens += max(0, int(prompt)) + max(0, int(completion))

    def exhausted(self):
        if self.requests >= self.max_requests:
            return "max_requests"
        if self.tokens >= self.max_tokens:
            return "max_tokens"
        return None

    def report(self):
        avg = self.tokens // max(1, self.requests)
        return f"{self.requests}轮/ {self.tokens}tokens /平均{avg}tokens每轮"

def est_tokens(text):
    """粗估 一个中文1个token，其他4字符一个token"""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return cjk + max(1, other //  4) # 取整

def est_messages_tokens(messages):
    """争端历史的估算，每条消息额外算4个结构开销"""
    total = 0
    for m in messages:
        total += 4
        total += est_tokens(str(m.get("content") or ""))
    return total

def trim(messages, limit, keep_last=4):
    """超了就丢最早的一问一答，永远保留最近 keep_last 条"""
    dropped = 0
    while est_messages_tokens(messages) > limit and len(messages) > keep_last:
        idx = next((i for i, m in enumerate(messages)
                    if m.get("role") == "user"), None)
        if idx is None or len(messages) - idx <= keep_last:
            break                     # 只剩最近几轮了，不能再裁
        messages.pop(idx)
        dropped += 1
        if idx < len(messages) and messages[idx].get("role") == "assistant":
            messages.pop(idx)         # 成对丢，别留下半句
            dropped += 1
    return dropped

def main():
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

    budget = Budget() # 预算

    while True:
        #首先检查下预算有没有耗尽
        reason = budget.exhausted()
        if reason:
            print(f"停止：{reason}({budget.report()})")
            break

        user_input = input("你> ").strip()
        if not user_input:
            continue
        if user_input.lower() in ("/exit","/quit","/q"):
            break

        messages.append({"role":"user","content":user_input})

        # 发请求前，先估、再副本上试裁、确认是否可行
        est = est_messages_tokens(messages)
        if est > budget.max_prompt_tokens:
            trial = list(messages)
            dropped = trim(trial, budget.max_prompt_tokens)
            if est_messages_tokens(trial) > budget.max_prompt_tokens:
                print(f"这一题太长（约 {est} tokens），开个新会话吧")
                messages.pop()
                continue
            messages[:] = trial #替换messages
            print(f"[裁剪] {est} > {budget.max_prompt_tokens}，丢掉 {dropped} 条历史")


        try:
            # 2. 带着完整历史发请求，而不是只发当前这一句
            resp = client.chat.completions.create(
                model=os.environ.get("ARK_MODEL", "doubao-seed-2-1-pro-260915"),
                messages=messages,
                stream=True,
                stream_options={"include_usage": True},
                max_tokens=800,
            )
        except Exception as e:
            budget.charge()         # 失败也记一次，防止无限重试
            messages.pop()
            print(f"请求失败{e}")
            continue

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
        save(messages)
        print("-" * 40)
        if usage:
            budget.charge(usage.prompt_tokens, usage.completion_tokens)
            log_usage(budget.requests, usage, est, len(messages))
            print(f"[tokens] prompt={usage.prompt_tokens} completion={usage.completion_tokens} total={usage.total_tokens}")

def test():
    b = Budget(max_prompt_tokens=500)
    fake = []
    for i in range(30):
        fake.append({"role": "user", "content": "第" + str(i) + "个问题，随便聊几句"})
        fake.append({"role": "assistant", "content": "回答" * 20})

        if est_messages_tokens(fake) > b.max_prompt_tokens:
            before = len(fake)
            trim(fake, b.max_prompt_tokens)
            print(f"第{i}轮：{before} 条 → {len(fake)} 条，估 {est_messages_tokens(fake)} tokens")
            break

if __name__ == "__main__":
    main()
    #test()
