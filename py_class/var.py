
class A:
    x = 1                       # 类属性：写在类体里，所有实例共享同一份
    def __init__(self, y :int):
        self.y = y              # 实例属性：每个实例各有一份

    def get(self):
        return self.x

a = A(3)
print(a.x,a.y)
print(a.__dict__) #{'y': 3}
a.x = 2
# a.x = 2 这一句不是修改类属性，
# 而是在 a 这个实例上新建了一个同名属性。
# 它像创建了一个遮盖层，盖住了类属性 A.x。
print(a.__dict__) #{'y': 3, 'x': 2}

b = A(5)
print(b.x,b.y)
print(b.__dict__) #{'y': 5}
print(A.x)        #还是1
print(A.get(b))
