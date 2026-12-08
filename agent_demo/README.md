- `from . import calc, clock` 是包内相对导入，`__init__.py` 充当汇总入口，`main.py` 只依赖它，不直接碰具体工具模块
- 每个工具模块只暴露一个 `register(registry)`，新增工具时改的只有 `__init__.py` 那一行 import 和元组，`main.py` 完全不动 —— 这就是插件式扩展的结构基础
- `main.py` 用了 `if __name__ == "__main__"`，所以它被别的模块导入时不会自动跑起来


