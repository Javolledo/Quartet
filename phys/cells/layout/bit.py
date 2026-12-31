"""Configuration bit qf_cfgbit: transmission-gate access, six transistors, one row high.

        BL --[WL / WLB]-- X --[gate Q, weak]-- VSS|VDD --[gate X]-- Q
              access          feedback inverter          forward inverter

One N strip and one P strip, three gate columns. The storage node X is written through the transmission
gate. The forward inverter drives Q, the feedback inverter holds X. The write is ratioed: the access gate
and the bit-line driver must overpower the feedback inverter, which is therefore long and, with a neck in
the Activ under its gate, narrow. X holds the data as written, Q is its inverse.
Q is the only output. X is labelled so that LVS and simulation can see it, but it is not a pin of the LEF:
a wire on the storage node would add load to the write and a way in for noise.
"""
from row import Cell, H, CO, GP, CO_GATE

# sizes chosen by sim/explore_bit.py and confirmed by sim/bit_char.py
WN, WP = 300, 900             # strips: access gate and forward inverter
LF, WFN, WFP = 400, 150, 150  # feedback inverter: channel length and widths (Activ neck)
N_Y0 = 770                    # N strip: leaves room below it for the WL contact and a router via on it
P_Y1 = 3010                   # P strip: leaves room above it for the WLB contact and a router via on it
NECK = 70                     # GatPoly to the wide part of the Activ (Gat.d)


def draw(ly, name="qf_cfgbit", sites=5, wn=WN, wp=WP, lf=LF, wfn=WFN, wfp=WFP):
    c = Cell(ly, name, sites)
    c.frame()
    ny0, ny1 = N_Y0, N_Y0 + wn
    py0, py1 = P_Y1 - wp, P_Y1
    neck = wfn < wn or wfp < wp
    gap1 = NECK + 70 if neck else CO_GATE          # contact to the feedback gate: Activ must enclose the contact

    # x positions: contact columns c0..c3 and gates g0..g2, centred in the cell
    span = 70 + CO + CO_GATE + GP + CO_GATE + CO + gap1 + lf + gap1 + CO + CO_GATE + GP + CO_GATE + CO + 70
    xa = (c.w - span) // 2 // 5 * 5
    assert xa >= 105, f"cell too narrow: needs {span + 210} nm"
    x = xa + 70
    cx, gx = [], []
    for gl, a, b in ((GP, CO_GATE, CO_GATE), (lf, gap1, gap1), (GP, CO_GATE, CO_GATE), (None, 0, 0)):
        cx.append(x + CO // 2)
        x += CO
        if gl is None:
            break
        gx.append((x + a, x + a + gl))
        x += a + gl + b
    xb = x + 70
    g0, g1, g2 = gx
    for kind, y0, y1, wf in (("n", ny0, ny1, wfn), ("p", py0, py1, wfp)):
        if wf < y1 - y0:                                   # neck under the feedback gate
            ym = (y0 + y1) // 2 // 5 * 5
            c.strip(kind, xa, g1[0] - NECK, y0, y1)
            c.strip(kind, g1[1] + NECK, xb, y0, y1)
            c.r("Activ", g1[0] - NECK, ym - wf // 2, g1[1] + NECK, ym - wf // 2 + wf)
        else:
            c.strip(kind, xa, xb, y0, y1)

    # source/drain contacts and Metal1
    ncy = c.sd(cx[0], ny0, ny1)[0]
    pcy = c.sd(cx[0], py0, py1)
    for i in (1, 2, 3):
        c.sd(cx[i], ny0, ny1)
        c.sd(cx[i], py0, py1)
    m_lo, m_hi = ncy - 80 - 50, pcy[-1] + 80 + 50
    straps = {i: c.r("Metal1", cx[i] - 80, m_lo, cx[i] + 80, m_hi) for i in (0, 1, 3)}   # BL, X, Q join N and P
    c.r("Metal1", cx[2] - 80, 0, cx[2] + 80, ncy + 80 + 50)                              # VSS
    c.r("Metal1", cx[2] - 80, pcy[0] - 80 - 50, cx[2] + 80, H)                           # VDD

    # gates. g0 is split: the lower piece is the NMOS of the access gate (WL), the upper one the PMOS (WLB)
    g0c = (g0[0] + g0[1]) // 2
    wl_y, wlb_y = 505, 3275                                   # contact centres
    assert ny0 - (wl_y + 80) >= 140 and (wlb_y - 80) - py1 >= 140
    # the router lands a Via1 on these pins with a Metal1 pad 210 high: that pad must clear the rail and the straps
    assert (wl_y - 105) - 220 >= 180 and m_lo - (wl_y + 105) >= 180
    assert (H - 220) - (wlb_y + 105) >= 180 and (wlb_y - 105) - m_hi >= 180
    c.r("GatPoly", g0[0], wl_y, g0[1], ny1 + 180)
    c.r("GatPoly", g0c - 150, wl_y - 150, g0c + 150, wl_y + 150)
    c.cont(g0c, wl_y)
    wl = c.r("Metal1", g0c - 285, wl_y - 80, g0c + 285, wl_y + 80)
    c.r("GatPoly", g0[0], py0 - 180, g0[1], wlb_y)
    c.r("GatPoly", g0c - 150, wlb_y - 150, g0c + 150, wlb_y + 150)
    c.cont(g0c, wlb_y)
    wlb = c.r("Metal1", g0c - 285, wlb_y - 80, g0c + 285, wlb_y + 80)
    for g in (g1, g2):
        c.r("GatPoly", g[0], ny0 - 180, g[1], py1 + 180)

    # cross coupling in the gap between the strips: two Metal1 tracks
    ya, yb = ny1 + 310, py0 - 290                             # centres of the lower (X) and upper (Q) track
    assert ya - 80 - ny1 >= 140 and py0 - (yb + 80) >= 140 and (yb - 80) - (ya + 130) >= 180
    # X -> gate of the forward inverter (g2), through a poly tab on the left of g2
    ta = g2[0] - 50                                           # contact centre: 30 nm inside the gate body
    assert (ta - 150) - g1[1] >= 180, "tab too close to the feedback gate"
    c.r("GatPoly", ta - 150, ya - 150, g2[0], ya + 150)
    c.cont(ta, ya)
    c.r("Metal1", cx[1] - 80, ya - 80, ta + 80, ya + 80)
    c.r("Metal1", ta - 80, ya - 130, ta + 80, ya + 130)
    assert (cx[3] - 80) - (ta + 80) >= 180 and (ya - 130) - (ncy + 130) >= 180
    # Q -> gate of the feedback inverter (g1)
    tb = g1[1] - 150
    assert tb - 80 - g1[0] >= 70 and (tb - 130) - (cx[1] + 80) >= 180
    c.cont(tb, yb)
    c.r("Metal1", tb - 130, yb - 80, cx[3] + 80, yb + 80)
    assert (pcy[0] - 130) - (yb + 80) >= 180

    c.pin("BL", "Metal1", straps[0], "INPUT")
    c.pin("X", "Metal1", straps[1], "OUTPUT", probe=True)      # the storage node: nothing may load it
    c.pin("Q", "Metal1", straps[3], "OUTPUT")
    c.pin("WL", "Metal1", wl, "INPUT")
    c.pin("WLB", "Metal1", wlb, "INPUT")

    c.fet("n", "BL", "WL", "X", wn, GP)
    c.fet("p", "BL", "WLB", "X", wp, GP)
    c.fet("n", "X", "Q", "VSS", wfn, lf)
    c.fet("p", "X", "Q", "VDD", wfp, lf)
    c.fet("n", "Q", "X", "VSS", wn, GP)
    c.fet("p", "Q", "X", "VDD", wp, GP)
    return c
