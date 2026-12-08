print("greet 模块被加载了")

def hello(name):
    return f"Hello, {name}"

if __name__ == "__main__":
    print(hello("本地调试"))
