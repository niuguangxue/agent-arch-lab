from datetime import datetime

def now():
    return datetime.now().strftime("%H:%M:%S")

def register(registry):
    registry["now"] = now
