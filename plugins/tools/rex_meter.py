"""Common Rex terminal meter. Percentages always represent consumed capacity."""
GREEN = '\033[38;2;17;144;115m'
AMBER = '\033[38;2;200;132;8m'
RED = '\033[38;2;214;58;64m'
DIM = '\033[2m'
RESET = '\033[0m'
COLORS = (GREEN, AMBER, RED)


def color(used):
    if used is None:
        return DIM
    return RED if used >= 90 else AMBER if used >= 80 else GREEN


def marker(used):
    if used is None or used < 80:
        return ' '
    return color(used) + ('!' if used >= 90 else '▲') + RESET


def bar(used, width, stale=False):
    if used is None or width <= 0:
        return ' ' * max(0, width)
    fill = round(max(0, min(100, used)) * width / 100)
    # Sub-segment loads use a small mark instead of inflating 1% to a whole segment.
    active = '▮' * fill if fill or used <= 0 else '▪'
    ink = DIM if stale else color(used)
    return ink + active + RESET + DIM + '·' * (width - len(active)) + RESET
