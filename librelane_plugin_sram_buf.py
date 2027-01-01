"""
LibreLane plugin: a strong buffer next to each signal input of the IHP SRAM macros
(see odb_sram_buf.py for why repair_design does not do this).

LibreLane loads this file automatically, as it imports any librelane_plugin_*
module from the directory it runs in (the repository root). The "meta" block
in src/config.json runs the step right before OpenROAD.RepairDesignPostGRT,
which places the new cells legally and repeats the global routing.
"""
import os
from decimal import Decimal

from librelane.config import Variable
from librelane.steps import Step
from librelane.steps.odb import OdbpyStep

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class BufferSramInputs(OdbpyStep):
    id = "Project.BufferSramInputs"
    name = "Buffer the Inputs of the IHP SRAM"

    config_vars = [
        Variable("SRAM_INPUT_BUFFER", str, "Cell placed next to each signal input of the SRAM macros.", default="sg13cmos5l_buf_4"),
        Variable("SRAM_INPUT_BUFFER_DISTANCE", Decimal, "Distance from the macro edge with the pins to the first choice of position.", units="µm", default=Decimal("8")),
    ]

    def get_script_path(self):
        return os.path.join(HERE, "odb_sram_buf.py")

    def get_command(self):
        return super().get_command() + [
            "--buffer", self.config["SRAM_INPUT_BUFFER"],
            "--distance", str(self.config["SRAM_INPUT_BUFFER_DISTANCE"]),
        ]
