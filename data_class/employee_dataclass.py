from dataclasses import dataclass, field
# @dataclass 用字段注解自动生成 __init__、__repr__、__eq__，
# 让 “以数据为主” 的类少写样板代码，
# 并且能直接配套 asdict()、replace() 等工具做序列化和复制。
@dataclass
class Employee:
    name: str
    dept: str
    salary: int

if __name__ == "__main__":
    e1 = Employee("aniu", "tech", 50000)
    e2 = Employee("aniu", "tech", 50000)
    print(e1)
    print(str(e1))
    print(e1 ==  e2)

