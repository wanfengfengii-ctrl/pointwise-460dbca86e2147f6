from workshop_core import Problem


PALETTE = frozenset(('蓝', '黄', '红'))


def require_color(value):
    if not isinstance(value, str) or value not in PALETTE:
        raise Problem(400, 'unknown_color')
    return value
