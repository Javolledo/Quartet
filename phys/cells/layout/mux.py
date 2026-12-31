"""16:1 multiplexer qf_mux16: a binary tree of 30 transmission gates, one row high.

Each level is a run of transmission-gate pairs  Ia -[g0]- O -[g1]- Ib  on one N strip and one P strip.
The four gates of every pair of a run hang from three horizontal GatPoly rails, so no gate inside the
run needs a contact:

    R3 (top)     = S    -> PMOS of g1
    R2 (middle)  = SB   -> NMOS of g1 and PMOS of g0
    R1 (bottom)  = S    -> NMOS of g0                      O = S ? Ia : Ib

R1 and R3 are the two ends of one vertical GatPoly line at the left of the run. That line is also the gate
of a small inverter that makes SB and feeds R2, so each run has one select pin and loads it with gates only.

The runs sit side by side in the order  level 1 (half) | level 0 | level 1 (half) | level 2 | level 3.
Level 1 is split in two so that at most six links cross any point of the cell: the 14 links from one level
to the next run on Metal3, and only the six inner routing tracks may be used. The two outer ones would come
within 0.10 um of the via stacks that the power grid of the digital flow drops on the Metal1 rails.
The price is a second select pin for level 1: S1A and S1B must be driven by the same signal.
Metal2 is used only as landing bars under the links, so it stays free over the 16 input columns.
"""
from row import Cell, H, CO, GP, CO_GATE

WN, WP = 300, 600
N_Y0, P_Y0 = 710, 2060
R_GAP = 360                    # rail to Activ: 180 past the Activ for the fingers of the other rail, 180 of space
TRACK = 420                    # Metal3 track pitch, on the routing grid of the PDK
PAIR = 1530                    # pitch of the pairs
ENTRY = 1065                   # inverter Activ left edge -> first pair Activ left edge


RUNS = ((1, (0, 1)), (0, tuple(range(8))), (1, (2, 3)), (2, (0, 1)), (3, (0,)))   # (level, pairs) left to right
TRACKS = range(2, 8)           # Metal3 tracks used, in units of TRACK from the bottom of the cell


def draw(ly, name="qf_mux16", wn=WN, wp=WP, runs=RUNS):
    levels = 1 + max(k for k, _ in runs)
    width = sum(ENTRY + len(js) * PAIR for _, js in runs)        # includes 105 of margin on each side
    c = Cell(ly, name, -(-width // 480))
    c.metals = 3
    c.frame()
    ny0, ny1, py0, py1 = N_Y0, N_Y0 + wn, P_Y0, P_Y0 + wp
    r1 = (ny0 - R_GAP - GP, ny0 - R_GAP)
    r2 = (1500, 1630)
    r3 = (py1 + R_GAP, py1 + R_GAP + GP)
    assert r1[0] >= 220 and r3[1] <= H - 220 and r2[0] - ny1 >= R_GAP and py0 - r2[1] >= R_GAP
    r2c = (r2[0] + r2[1]) // 2

    def column(xc):
        """Source/drain column: contacts on both strips and the Metal1 strap that joins them."""
        n = c.sd(xc, ny0, ny1)
        p = c.sd(xc, py0, py1)
        return c.r("Metal1", xc - 80, n[0] - 130, xc + 80, p[-1] + 130)

    def node(k, j):
        return f"I{j}" if k == 0 else (f"n{k}_{j}" if k < levels else "Y")

    pos = {}             # (level, pair) -> x centres of its columns (ia, o, ib)
    xa = (c.w - (width - 210)) // 2 // 5 * 5      # centre the content
    assert xa >= 105
    m_lo = m_hi = None
    split = {k: sum(1 for kk, _ in runs if kk == k) > 1 for k, _ in runs}
    seen = {}
    for k, js in runs:
        tag = "AB"[seen.get(k, 0)] if split[k] else ""
        seen[k] = seen.get(k, 0) + 1
        s, sb = f"S{k}{tag}", f"SB{k}{tag}"
        # ---- entry: inverter S -> SB, the vertical poly line, the contacts of S and of R2 ----
        xv, xe, xs = xa + 150, xa + 405, xa + 660
        for kind, y0, y1 in (("n", ny0, ny1), ("p", py0, py1)):
            c.strip(kind, xa, xa + 810, y0, y1)
        nv = c.sd(xv, ny0, ny1)
        pv = c.sd(xv, py0, py1)
        c.r("Metal1", xv - 80, 0, xv + 80, nv[0] + 130)
        c.r("Metal1", xv - 80, pv[0] - 130, xv + 80, H)
        st = column(xs)
        m_lo, m_hi = st[1], st[3]
        c.r("GatPoly", xe - 65, r1[0], xe + 65, r3[1])
        c.fet("n", sb, s, "VSS", wn, GP)
        c.fet("p", sb, s, "VDD", wp, GP)
        # S pin: contact on a tab at the left of the line, in the gap between the strips
        ys = 1460
        c.r("GatPoly", xe - 265, ys - 150, xe + 65, ys + 150)
        c.cont(xe - 115, ys)
        spin = c.r("Metal1", xe - 195, ys - 285, xe - 35, ys + 285)
        assert (ys - 285) - (nv[0] + 130) >= 180 and (pv[0] - 130) - (ys + 285) >= 180
        # the router lands a Via1 on this pin with a Metal1 pad 210 wide: 25 more on each side
        assert (xs - 80) - (xe - 35 + 25) >= 180
        c.pin(s, "Metal1", spin, "INPUT")
        # R2 starts at a pad under a Metal1 jog of the SB strap
        xr = xe + 395
        c.r("GatPoly", xr - 150, r2c - 150, xr + 150, r2c + 150)
        c.cont(xr, r2c)
        c.r("Metal1", xs - 80, r2c - 80, xr + 130, r2c + 80)
        # ---- the pairs ----
        x = xa + ENTRY
        assert (x + 150 - 105) - (xr + 130) >= 180
        gate_right = xr
        for j in js:
            ia, g0, o, g1, ib = x + 150, x + 340, x + 660, x + 850, x + 1170
            for kind, y0, y1 in (("n", ny0, ny1), ("p", py0, py1)):
                c.strip(kind, x, x + 1320, y0, y1)
            for xc in (ia, o, ib):
                column(xc)
            c.r("GatPoly", g0, r1[0], g0 + GP, ny1 + 180)          # NMOS of g0, from R1
            c.r("GatPoly", g0, r2[0], g0 + GP, py1 + 180)          # PMOS of g0, from R2
            c.r("GatPoly", g1, ny0 - 180, g1 + GP, r2[1])          # NMOS of g1, from R2
            c.r("GatPoly", g1, py0 - 180, g1 + GP, r3[1])          # PMOS of g1, from R3
            pos[k, j] = (ia, o, ib)
            a, b, out = node(k, 2 * j + 1), node(k, 2 * j), node(k + 1, j)
            c.fet("n", a, s, out, wn, GP)
            c.fet("p", a, sb, out, wp, GP)
            c.fet("n", b, sb, out, wn, GP)
            c.fet("p", b, s, out, wp, GP)
            gate_right = g1 + GP
            x += PAIR
        c.r("GatPoly", xe - 65, r1[0], gate_right - 510, r1[1])
        c.r("GatPoly", xr - 150, r2[0], gate_right, r2[1])
        c.r("GatPoly", xe - 65, r3[0], gate_right, r3[1])
        xa = x

    # ---- pins of inputs and output ----
    for j in range(1 << (levels - 1)):
        ia, o, ib = pos[0, j]
        c.pin(f"I{2 * j + 1}", "Metal1", (ia - 80, m_lo, ia + 80, m_hi), "INPUT")
        c.pin(f"I{2 * j}", "Metal1", (ib - 80, m_lo, ib + 80, m_hi), "INPUT")
    yo = pos[levels - 1, 0][1]
    c.pin("Y", "Metal1", (yo - 80, m_lo, yo + 80, m_hi), "OUTPUT")

    # ---- links between levels on Metal3 ----
    wires = []
    for (k, j), (_, o, _) in pos.items():
        if k < levels - 1:
            ia, _, ib = pos[k + 1, j // 2]
            wires.append(tuple(sorted((o, ia if j % 2 else ib))))
    wires.sort()
    ends = {}                                   # track -> x of the last landing on it
    for x0, x1 in wires:
        t = next((t for t in TRACKS if ends.get(t, -10**9) + 500 <= x0), None)
        assert t is not None, "out of Metal3 tracks"
        ends[t] = x1
        yt = t * TRACK
        for xc in (x0, x1):
            yv = min(max(yt, m_lo + 145), m_hi - 145)
            c.r("Metal1", xc - 105, yv - 145, xc + 105, yv + 145)
            c.via1(xc, yv)
            y0, y1 = min(yv, yt) - 145, max(yv, yt) + 145
            if y1 - y0 < 720:
                y0 = ((y0 + y1) // 2 - 360) // 5 * 5
                y1 = y0 + 720
            assert y0 >= 430 and y1 <= H - 430, "Metal2 too close to the rails"
            c.r("Metal2", xc - 100, y0, xc + 100, y1)
            c.via2(xc, yt)
        c.r("Metal3", x0 - 145, yt - 100, x1 + 145, yt + 100)
    c.tracks_used = len(ends)
    return c


CELLS = {"qf_mux16": lambda ly: draw(ly)}
