"""Section 10. All tables are in selector order, starting at bit zero."""
GROUPS = ((0, 1, 17, 18), (4, 5, 6, 7), (8, 9, 13, 14), (2, 3, 15, 16))
POOL = (*range(35, 40), 10, 11, 12, *range(19, 35))


def choices(e, i):
    turn = e // 4
    fixed = []
    for h, group in enumerate(GROUPS):
        a = (i - h * turn) % 4
        fixed.extend(group[b] for b in sorted((a, (a - 1) % 4)))
    own = POOL[(i - e) % 4::4]
    far = POOL[(i + 2 - e) % 4::4]
    return [*fixed, *own, far[2 * turn % 6], far[(2 * turn + 1) % 6]]


n, first, k, sel, cnt, ce, ce_sel, ctl_sel = 16, 8, 4, 4, 1, 1, 1, 4
outputs = range(13)
crossbar = [[choices(e, i) for i in range(4)] for e in range(16)]
taps = [sorted((j + a) % 16 for a in (0, 1, 3, 5, 9, 10, 12)) for j in outputs]
control_sources = [[*head, *range(19, 30)] for head in ((5, 7, 8, 9), (0, 4, 7, 17), (5, 7, 8, 9))]
layout = dict(element=range(0, 512, 32), comb=512, ce=528, out=range(544, 596, 4),
              cnt=[596], ctl=[608, 613, 618])
used = (1 << 560) - 1 | (0x777F << 560) | (0x7777 << 576) | (0x3F7 << 592) | (0x7FFF << 608)


def source(kind, i):
    return i + dict(x=0, q=19, l=19, c=35)[kind]


def inverted(j):
    return j < 4


def direct(j):
    return [17, 18] if j == 4 else []
