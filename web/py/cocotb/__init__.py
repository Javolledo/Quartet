# SPDX-License-Identifier: Apache-2.0
"""The part of cocotb that the devices of verif/devices use, for a page without a simulator.

The same device files run here and in the tests. In the tests cocotb drives them on a simulator of Verilog. Here this
folder does, and the time goes on with the model of the chip."""
from .kernel import kernel

start_soon = kernel.start_soon
