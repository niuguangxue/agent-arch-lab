from . import calc, clock, echo

def build_registry():
    registry = {}
    for module in (calc, clock, echo):
        module.register(registry)
    return registry

