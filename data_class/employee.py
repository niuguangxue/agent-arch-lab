# 传统写法：繁琐的样板代码
class Employee:
    def __init__(self, name: str, dept: str, salary: int):
        self.name = name
        self.dept = dept
        self.salary = salary

    def __repr__(self):
        return f"Employee(name={self.name}, dept={self.dept}, salary={self.salary})"

    def __eq__(self, other):
        # 比较逻辑也要手写...
        if not isinstance(other, Employee):
            return False
        return (self.name, self.dept, self.salary) == (other.name, other.dept, other.salary)

if __name__ == "__main__":
    e1 = Employee("aniu", "tech", 50000)
    e2 = Employee("aniu", "tech", 50000)
    print(e1)
    print(str(e1))
    print(e1 ==  e2)
