"""Draws the wires around the replacement, from the simulation: writes board.svg next to this file. About half a minute.

    .venv/bin/python -B examples/board/picture.py"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LANES = (("uio0", "USB", "D+", "stay"), ("uio2", "I2C", "SDA", "stay"), ("ui4", "CAN", "bus", "stay"), ("uio5", "PS/2", "clock", "stay"),
         ("uio6", "LIN", "bus", "stay"), ("uo4", "UART", "TX", "old"), ("uo0", "10BASE-T", "TX+", "new"))
WIDTH, LEFT, RIGHT = 960, 132, 16           # px
PLOT = WIDTH - LEFT - RIGHT
PITCH, HIGH, TOP = 30, 16, 64               # of a lane, of its signal, and the room above the first one
CLOSE = 1.6                                 # px: edges closer than this are drawn as a block
STYLE = """
  svg { --surface: #ffffff; --ink: #191919; --soft: #666666; --band: #efefef; --old: #257de0; --new: #f47230; }
  @media (prefers-color-scheme: dark) {
    svg { --surface: #191919; --ink: #efefef; --soft: #9c9c9c; --band: #383838; --old: #338ced; --new: #e76624; } }
  text { font: 13px system-ui, sans-serif; fill: var(--ink); } .soft { fill: var(--soft); } .title { font-weight: 600; }
  .band { fill: var(--band); } .axis { stroke: var(--soft); fill: none; }
  path { fill: none; stroke-width: 1.5; } .stay { stroke: var(--ink); } .old { stroke: var(--old); } .new { stroke: var(--new); }
  rect.stay { fill: var(--ink); } rect.old { fill: var(--old); } rect.new { fill: var(--new); } rect { stroke: none; }
"""


def wave(edges, begin, end, top, kind):
    """One wire from begin to end. edges: (time, level)."""
    scale = PLOT / (end - begin)
    place = lambda time: LEFT + (time - begin) * scale
    height = lambda level: top + (0 if level else HIGH)
    before = [level for time, level in edges if time < begin]
    inside = [(place(time), level) for time, level in edges if begin <= time < end]
    level = before[-1] if before else (1 - inside[0][1] if inside else 1)
    path, blocks = [f"M{LEFT} {height(level)}"], []
    at = 0
    while at < len(inside):
        last = at
        while last + 1 < len(inside) and inside[last + 1][0] - inside[last][0] < CLOSE:
            last += 1
        (x, _), (x_last, level) = inside[at], inside[last]
        path.append(f"H{x:.1f}")
        if last - at > 2:
            blocks.append(f'<rect class="{kind}" x="{x:.1f}" y="{top}" width="{max(x_last - x, 1):.1f}" height="{HIGH}"/>')
            path.append(f"M{x_last:.1f} {height(level)}")
        else:
            path += [f"H{x:.1f}V{height(value)}" for x, value in inside[at:last + 1]]
        at = last + 1
    path.append(f"H{LEFT + PLOT}")
    return "".join(blocks) + f'<path class="{kind}" d="{"".join(path)}"/>'


def panel(seen, begin, end, top, title, unit, step, loads=(), zoom=None):
    """The seven wires, a time axis, and the loads as bands. Times in ps."""
    scale = PLOT / (end - begin)
    bottom = top + TOP + PITCH * len(LANES)
    parts = [f'<text class="title" x="16" y="{top + 18}">{title}</text>']
    for first, last, text in loads:
        x, width = LEFT + (first - begin) * scale, (last - first) * scale
        parts.append(f'<rect class="band" x="{x:.1f}" y="{top + TOP - 12}" width="{width:.1f}" height="{bottom - top - TOP + 8}"/>')
        parts.append(f'<text class="soft" text-anchor="middle" x="{x + width / 2:.1f}" y="{top + TOP - 18}">{text}</text>')
    for row, (pin, name, wire, kind) in enumerate(LANES):
        y = top + TOP + PITCH * row
        parts.append(f'<text x="16" y="{y + 13}">{name} <tspan class="soft">{wire}</tspan></text>')
        parts.append(wave(seen[pin], begin, end, y, kind))
    if zoom:
        x = LEFT + (sum(zoom) / 2 - begin) * scale
        parts.append(f'<path class="axis" d="M{x:.1f} {top + TOP - 12}V{bottom}"/>')
    parts.append(f'<path class="axis" d="M{LEFT} {bottom}H{LEFT + PLOT}"/>')
    for tick in range(int((end - begin) / (step * unit[0])) + 1):
        x = LEFT + tick * step * unit[0] * scale
        parts.append(f'<path class="axis" d="M{x:.1f} {bottom}v5"/>')
        parts.append(f'<text class="soft" text-anchor="middle" x="{x:.1f}" y="{bottom + 20}">{tick * step}{" " + unit[1] if not tick else ""}</text>')
    return "\n".join(parts), bottom + 34


def draw(seen, loads, begin, end):
    """seen: {pin: [(ps, level)]}. loads: the two changes, (from, to) in ps."""
    first, last = loads[0]
    frame = next(time for time, _ in seen["ui4"] if time > first + 0.3 * (last - first))        # one of CAN, to see its bits too
    zoom = (frame - 3e6, frame + 27e6)
    texts = [f"load {name}: {(last - first) / 1e9:.1f} ms" for (first, last), name in zip(loads, ("10BASE-T", "UART"))]
    whole, bottom = panel(seen, begin, end, 0, "One chip. The UART becomes an Ethernet port and a UART again, and the rest go on",
                          (1e9, "ms"), 1, [(*load, text) for load, text in zip(loads, texts)], zoom)
    close, bottom = panel(seen, *zoom, bottom, "30 us of the first load, at the thin line above", (1e6, "us"), 5)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {bottom}" role="img" '
            f'aria-label="Wires of seven protocols of one chip while one of them is replaced">\n<style>{STYLE}</style>\n'
            f'<rect width="{WIDTH}" height="{bottom}" style="fill: var(--surface)"/>\n{whole}\n{close}\n</svg>\n')


if __name__ == "__main__":
    environment = {**os.environ, "COCOTB_TEST_FILTER": "picture", "BOARD_PICTURE": str(HERE / "board.svg")}
    environment.pop("CHIP", None)
    sys.exit(subprocess.call([sys.executable, "-B", str(HERE.parents[1] / "verif/bench/run.py"), str(HERE)], env=environment))
