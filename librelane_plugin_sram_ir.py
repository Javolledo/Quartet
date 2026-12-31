"""
LibreLane plugin: IR drop report with the IHP SRAM macros as their GDS has them.

The SRAM LEF has a Metal4 obstruction across its power columns, between VDD! (y < 38.825)
and VDDARRAY! (y > 45.465). The GDS has no Metal4 there. The VPWR stripes that
Project.ExtendPowerStripes draws have to cross it, and OpenROAD >= 26.4 (LibreLane 3.1.0)
calls each crossing a short: PSM-0043, then PSM-0069, and the flow stops.

Project.SramIRDropReport replaces OpenROAD.IRDropReport ("substituting_steps" in config.json).
It is the same analysis on a scratch copy of the database, where the Metal4 obstruction of
each SRAM is cut down to the metal its GDS really has (plus the Metal4 spacing). A stripe that
crosses real metal of another net is still an error. The scratch copy is used for nothing else:
routing, GDS, LEF, LVS and DRC use the PDK's files, unedited.
"""
import json
import os

from librelane.common import Path
from librelane.state import DesignFormat, State
from librelane.steps import OpenROAD, Step

HERE = os.path.dirname(os.path.abspath(__file__))
METAL4 = (50, 0)     # GDS layer and datatype
SPACING = 0.21       # um, minimum Metal4 spacing


@Step.factory.register()
class SramIRDropReport(OpenROAD.IRDropReport):
    id = "Project.SramIRDropReport"
    name = "IR Drop Report (SRAM obstructions as in the GDS)"

    def run(self, state_in, **kwargs):
        import klayout.db as kdb

        metal = {}   # macro -> rectangles of its Metal4 plus spacing, in nm
        for name, macro in (self.config["MACROS"] or {}).items():
            if not name.startswith("RM_IHPSG13_"):
                continue
            layout = kdb.Layout()
            for gds in macro.gds:
                layout.read(str(gds))
            region = kdb.Region(layout.cell(name).begin_shapes_rec(layout.layer(*METAL4)))
            region = region.merged().transformed(kdb.ICplxTrans(layout.dbu * 1000))
            region.size(round(SPACING * 1000))
            metal[name] = [[b.left, b.bottom, b.right, b.top]
                           for p in region.merged().decompose_trapezoids_to_region().each() for b in [p.bbox()]]
        cuts = os.path.join(self.step_dir, "sram_metal4.json")
        with open(cuts, "w") as f:
            json.dump(metal, f)
        scratch = os.path.join(self.step_dir, "scratch.odb")
        self.run_subprocess(
            [self.get_openroad_path(), "-exit", "-no_splash", "-python", os.path.join(HERE, "odb_sram_obs.py"),
             str(state_in[DesignFormat.ODB]), scratch, cuts],
            log_to=os.path.join(self.step_dir, "scratch.log"),
        )
        views, metrics = super().run(State(state_in, overrides={DesignFormat.ODB: Path(scratch)}), **kwargs)
        os.unlink(scratch)
        return views, metrics
