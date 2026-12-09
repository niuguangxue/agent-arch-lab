# 消息历史
msgs = []
msgs.append({"role": "user", "content": "北京天气怎么样"})
msgs.append({"role": "assistant", "content": "晴，8-15℃"})
msgs.append({"role": "user", "content": "那上海呢"})

print(len(msgs))
print(msgs[-1])
print(msgs[-2])
print(msgs[-2:])

# 不可变签名，能当字典键
cache = {("calc", "add", 3, 4): 7}
print(cache[("calc", "add", 3, 4)])
cache[("calc", "add", 3, 4)] = 9
print(cache[("calc", "add", 3, 4)])

#{["calc"]: 1}
# 能当键的前提是 “可哈希”，也就是创建后不能变。
# tuple 行、list 不行 ——
# 这是为什么 ToolCall.key() 里先用 repr(v) 转成字符串再拼 key，
# 而不是直接拿 args 字典去做键。

# dict —— 工具注册表
tools = {}
tools["calc"]  = lambda a, b: a + b
tools["upper"] = lambda s: s.upper()

print(list(tools))
print(tools["calc"](3, 4))
print(tools.get("weather", "没有这个工具"))

# set —— 去重 + O (1) 判断
# set 不保证顺序
calls = ["calc", "calc", "upper", "calc"]
s = set(calls)
print(s, len(s))
print("upper" in s)

# Counter —— 防死循环的 seen
from collections import Counter

seen = Counter()
for act in ["calc(3,4)", "calc(3,4)", "upper(abc)", "calc(3,4)"]:
    seen[act] += 1
    if seen[act] >= 3:
        print("判死循环，停")
        break

# deque —— 只保留最近 N 轮
# list 是连续内存，删掉第 0 个，
# 后面所有元素都得往前挪一格；
# deque 是分块的双端队列，从哪头拿都只动一小块。
from collections import deque

hist = deque(["第1轮", "第2轮", "第3轮", "第4轮", "第5轮", "第6轮"])
while len(hist) > 4:
    hist.popleft()
print(list(hist))

# defaultdict —— 按类型分组
# by_kind["tool"] 第一次访问就自动建好空 list，不用先判断键在不在。
from collections import defaultdict

steps = [("s0", "tool"), ("s1", "final"), ("s2", "tool")]
by_kind = defaultdict(list)
for idx, kind in steps:
    by_kind[kind].append(idx)
print(dict(by_kind))

# 普通字典的做法
normal_dict = {}
if 'a' not in normal_dict:
    normal_dict['a'] = 0
normal_dict['a'] += 1  # 现在可以安全累加了

# 使用 int 作为工厂函数，缺失的键默认值为 0
dd = defaultdict(int)
dd['a'] += 1  # 直接操作，无需检查
print(dd['a'])  # 输出: 1
