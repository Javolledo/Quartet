"""Row template for hand-drawn cells that abut the sg13cmos5l standard cells.

Everything is in nanometres on the 5 nm grid. The frame (rails, ties, NWell, pSD band) copies the geometry
of sg13cmos5l_inv_1 and sg13cmos5l_fill_1, so a cell made here can sit in a standard-cell row, share the
rails and the well with its neighbours, and bring its own substrate and well ties like every library cell.

Design rules used (IHP SG13G2 layout rules, the values of the KLayout deck sg13g2_tech_default.json):
  Activ   width 150, space 210, past the gate 230 (Act.c)
  GatPoly width 130, space 180, past Activ 180 (Gat.c), to Activ 70 (Gat.d)
  Cont    160 x 160, space 180, Activ and GatPoly enclosure 70, to gate 110 (Cnt.f), on GatPoly to Activ 140 (Cnt.e)
  Metal1  width 160, space 180, area 0.09 um2, Cont enclosure 0 with 50 on two opposite sides
  Via1    190 x 190, space 220, Metal1 enclosure 10 with 50 on two opposite sides
  Metal2  width 200, space 210, area 0.144 um2, Via1 enclosure 5 with 50 on two opposite sides
  NWell   encloses P+Activ by 310, 310 to N+Activ;  pSD encloses P+Activ by 180, 180 to N+Activ, 300 around a PFET gate
"""
import klayout.db as kdb

DBU = 0.001
L = dict(Activ=(1, 0), GatPoly=(5, 0), Cont=(6, 0), Metal1=(8, 0), Metal1_pin=(8, 2), Metal1_text=(8, 25),
         Metal2=(10, 0), Metal2_pin=(10, 2), Metal2_text=(10, 25), Via1=(19, 0),
         Via2=(29, 0), Metal3=(30, 0), Metal3_pin=(30, 2), Metal3_text=(30, 25),
         pSD=(14, 0), NWell=(31, 0), prBoundary=(189, 4))

SITE = 480          # CoreSite width
H = 3780            # row height
RAIL = 220          # half width of the Metal1 rails
TIE = 150           # half width of the tie Activ under the rails
NW_Y0 = 1750        # lower edge of the NWell
PSD_Y0, PSD_Y1 = 1760, 3600
CO, GP, M1W = 160, 130, 160
CO_GATE = 110       # Cont to gate
PITCH = CO + 2 * CO_GATE + GP     # 510: contacted gate pitch at minimum length


class Cell:
    def __init__(self, layout, name, sites):
        self.ly = layout
        self.name = name
        self.w = sites * SITE
        self.c = layout.create_cell(name)
        self.pins = {}          # name -> (layer, [boxes], direction, use)
        self.probes = set()     # pins that exist only in the transistor-level views
        self.devices = []       # (type, d, g, s, b, w, l) for the reference netlist
        self._li = {k: layout.layer(*v) for k, v in L.items()}

    # --- primitives -------------------------------------------------------------------------------
    def r(self, layer, x0, y0, x1, y1):
        assert x0 < x1 and y0 < y1, (layer, x0, y0, x1, y1)
        assert all(v % 5 == 0 for v in (x0, y0, x1, y1)), ("off grid", layer, x0, y0, x1, y1)
        self.c.shapes(self._li[layer]).insert(kdb.Box(x0, y0, x1, y1))
        return (x0, y0, x1, y1)

    def cont(self, xc, yc):
        return self.r("Cont", xc - 80, yc - 80, xc + 80, yc + 80)

    def via1(self, xc, yc):
        return self.r("Via1", xc - 95, yc - 95, xc + 95, yc + 95)

    def via2(self, xc, yc):
        return self.r("Via2", xc - 95, yc - 95, xc + 95, yc + 95)

    def pin(self, name, layer, box, direction="INPUT", use="SIGNAL", label=True, probe=False):
        """Mark an existing metal shape as a pin: pin purpose, one text label, and a LEF port.
        probe=True: a port of the transistor-level views only (GDS label, CDL, SPICE), for LVS and simulation.
        It gets no pin in LEF, Liberty and Verilog, so the digital flow cannot connect to it."""
        x0, y0, x1, y1 = box
        if probe:
            self.probes.add(name)
        self.r(layer + "_pin", x0, y0, x1, y1)
        if label and name not in self.pins:
            self.c.shapes(self._li[layer + "_text"]).insert(kdb.Text(name, kdb.Trans((x0 + x1) // 2, (y0 + y1) // 2)))
        self.pins.setdefault(name, (layer, [], direction, use))[1].append(box)

    # --- frame ------------------------------------------------------------------------------------
    def frame(self):
        w = self.w
        self.r("prBoundary", 0, 0, w, H)
        self.r("NWell", -240, NW_Y0, w + 240, H + 390)
        self.r("pSD", -70, PSD_Y0, w + 70, PSD_Y1)          # PMOS implant band
        self.r("pSD", -70, -180, w + 70, 180)               # substrate tie implant
        self.r("Activ", 0, -TIE, w, TIE)                    # substrate tie (P+ in the substrate)
        self.r("Activ", 0, H - TIE, w, H + TIE)             # well tie (N+ in the NWell)
        vss = self.r("Metal1", 0, -RAIL, w, RAIL)
        vdd = self.r("Metal1", 0, H - RAIL, w, H + RAIL)
        for x in range(SITE // 2, w, SITE):
            self.cont(x, 0)
            self.cont(x, H)
        self.pin("VSS", "Metal1", vss, "INOUT", "GROUND")
        self.pin("VDD", "Metal1", vdd, "INOUT", "POWER")

    # --- transistors ------------------------------------------------------------------------------
    def strip(self, kind, x0, x1, y0, y1):
        """One Activ strip. kind 'n' sits in the substrate, 'p' in the NWell under the pSD band."""
        if kind == "n":
            assert y0 >= TIE + 210 and y1 <= NW_Y0 - 310, "N strip outside its window"
        else:
            assert y0 >= NW_Y0 + 310 and y1 <= PSD_Y1 - 180 and y1 <= H - TIE - 210, "P strip outside its window"
        return self.r("Activ", x0, y0, x1, y1)

    def sd(self, xc, y0, y1, n=None):
        """Source/drain contacts in the column centred at xc of a strip from y0 to y1. Returns their y centres."""
        room = (y1 - y0) - 2 * 70
        n = n or max(1, (room + 180) // (CO + 180))
        if n == 1:
            ys = [(y0 + y1) // 2]
        else:
            step = (room - CO) // (n - 1) // 5 * 5
            ys = [y0 + 70 + 80 + i * step for i in range(n)]
        ys = [y // 5 * 5 for y in ys]
        for y in ys:
            self.cont(xc, y)
        return ys

    def fet(self, typ, d, g, s, w, l):
        self.devices.append((typ, d, g, s, "VSS" if typ == "n" else "VDD", w, l))

    @property
    def antenna(self):
        """Per pin: (gate oxide area, diffusion area) in um2, from the transistor list.
        Diffusion is counted as a contacted source/drain, 0.34 um long, per transistor terminal on the net."""
        a = {}
        for typ, d, g, s, b, w, l in self.devices:
            ga, da = a.get(g, (0, 0)); a[g] = (ga + w * l / 1e6, da)
            for n in (d, s):
                ga, da = a.get(n, (0, 0)); a[n] = (ga, da + w * 340 / 1e6)
        return {k: v for k, v in a.items() if k in self.pins and k not in ("VDD", "VSS")}

    @property
    def lef_pins(self):
        return {k: v for k, v in self.pins.items() if k not in self.probes}


def new_layout():
    ly = kdb.Layout()
    ly.dbu = DBU
    return ly
