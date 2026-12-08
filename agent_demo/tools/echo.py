def echo():
    return "this is a demo"

def register(registry):
    registry["echo"] = echo
