from tools import build_registry

if __name__ == "__main__":
    registry = build_registry()
    print("已注册工具:", list(registry))
    print("add(2, 3) =", registry["add"](2, 3))
    print("now() =", registry["now"]())
    print("echo() =", registry["echo"]())
