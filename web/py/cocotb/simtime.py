# SPDX-License-Identifier: Apache-2.0
from .kernel import kernel

UNITS = {"ps": 1, "step": 1, "ns": 1000, "us": 1_000_000}


def get_sim_time(unit="step"):
    size = UNITS[unit]
    return kernel.now if size == 1 else kernel.now / size
