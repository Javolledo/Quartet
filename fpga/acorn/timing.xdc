# Timing of the Acorn bitstream for Vivado. The balls are in acorn.xdc. The open tools do not read this file.
# No clock pair has a blanket exception: each crossing is named with its first flip-flop and its reason.

# ---- Clocks

# Oscillator of the card. PLAN.md, section "Pins".
create_clock -name clk200 -period 5.000 [get_ports clk200_p_i]
# The chip and all the logic of this folder: 1200 MHz / CLK_DIV. Vivado derives the period from the MMCM.
create_generated_clock -name clk_chip [get_pins u_clock_gen/u_mmcm/CLKOUT0]
# TCK of the Pi. Nothing is clocked by it: jtag_sample takes it as data. 3 MHz is what that module can follow at 60 MHz
# (4 clocks high and 4 low, with some left), and OpenOCD on the Pi stays far below.
create_clock -name jtag_tck -period 333.000 [get_pins u_bscan_host/TCK]
# SCK of the flash leaves from a flip-flop of the guard, at half the clock of the chip at most.
create_generated_clock -name flash_sck -source [get_pins u_flash_guard/sck_q_reg/C] -divide_by 2 [get_pins u_startup/USRCCLKO]
# The Pi has its own clock, with no relation to ours. This one exists only to give its four wires a name and a delay.
create_clock -name pi_wire -period 16.667

# ---- The flash, S25FL256S. Times in ns

# S25FL256S, data sheet 001-98283 Rev. *T, AC characteristics for 2.7 to 3.6 V: output valid 8.0 after SCK falls (tV). It
# holds the old bit for 2 more (tHO), and here that counts as 0. MOSI 1.5 before and 2 after the rise of SCK (tSU, tHD), CS 3
# before and 3 after it (tCSS, tCSH).
# DS181 v1.27.1, table 66, grade -3, TUSRCCLKO: from USRCCLKO to the pin CCLK 0.50 at least and 6.00 at most.
# Traces: no public drawing gives their length. So the worst that fits on the card, M.2 2280, 22 by 80 mm: twice its diagonal,
# 166 mm, at 7 ps for each mm is 1.2 for any trace, and 0 for the one it is compared with.
#   in,  max: 6.0 + 8.0 + 1.2 + 1.2      in,  min: 0.5 + 0
#   MOSI max: 1.5 - 0.5 + 1.2            MOSI min: -(2 + 6.0 + 1.2)
#   CS   max: 3.0 - 0.5 + 1.2            CS   min: -(3 + 6.0 + 1.2)
set_input_delay  -clock flash_sck -clock_fall -max 16.4 [get_ports flash_miso_i]
set_input_delay  -clock flash_sck -clock_fall -min  0.5 [get_ports flash_miso_i]
set_output_delay -clock flash_sck -max   2.2 [get_ports flash_mosi_o]
set_output_delay -clock flash_sck -min  -9.2 [get_ports flash_mosi_o]
set_output_delay -clock flash_sck -max   3.7 [get_ports flash_cs_n_o]
set_output_delay -clock flash_sck -min -10.2 [get_ports flash_cs_n_o]
# flash_guard moves CS and MOSI a whole clock away from each rising edge of SCK, before and after (its header, and
# proof/). So the hold edge is one clock of the chip earlier than the one that Vivado takes.
set_multicycle_path 1 -hold -start -from [get_clocks clk_chip] -to [get_clocks flash_sck]
# The program of the chip chooses when it takes MISO (pi/flash_late.v). This says: two clocks of the chip after the fall
# of SCK. At 30 MHz of SCK that is late = 2 and nothing less. It is a condition for the programs, see 60MHZ.md.
set_multicycle_path 2 -setup -end -from [get_clocks flash_sck] -to [get_clocks clk_chip]
set_multicycle_path 1 -hold  -end -from [get_clocks flash_sck] -to [get_clocks clk_chip]

# WP and HOLD keep one level while the pads are on, and no edge of SCK looks at them: one clock to arrive.
set_output_delay -clock clk_chip 0 [get_ports {flash_wp_n_o flash_hold_n_o}]
# The release of CCLK: the guard holds CS high for clocks before and after it.
set_max_delay -datapath_only -from [get_pins u_flash_guard/released_q_reg*/C] -to [get_pins u_startup/USRCCLKTS] 16.667

# ---- The four wires to the Pi

# UART, I2C, 1-Wire, SPI at a few MHz: each side samples the other with its own clock. Out: a clock to arrive.
# In: into the first flip-flop of input_sync, and the four wires stay within a clock of each other. The 12 is below the
# 16.667 because here Vivado adds the delay of our clock tree, 2 to 4. The -5 is no requirement, as an early wire does no
# harm: it is under any delay that exists, and with it both sides of the path are checked.
set_input_delay  -clock pi_wire 0 [get_ports {pi_io[*]}]
set_output_delay -clock pi_wire 0 [get_ports {pi_io[*]}]
set_max_delay -from [get_ports {pi_io[*]}] -to [get_pins {u_chip/u_input_sync/pin_q1_reg[*]/D u_status_sync/pin_q1_reg[*]/D}] 12
set_min_delay -from [get_ports {pi_io[*]}] -to [get_pins {u_chip/u_input_sync/pin_q1_reg[*]/D u_status_sync/pin_q1_reg[*]/D}] -5
# Bits 17 to 24 of the status word are uio_in as it is, with no synchroniser (top.sv, status). Capture-DR takes them once
# and they only go out on TDO, clocks later: a wire that moves at that moment reads as either level, and nothing else.
set_max_delay -from [get_ports {pi_io[*]}] -to [get_pins {u_jtag_regs/shift_reg_q_reg[17]/D u_jtag_regs/shift_reg_q_reg[18]/D u_jtag_regs/shift_reg_q_reg[19]/D u_jtag_regs/shift_reg_q_reg[20]/D u_jtag_regs/shift_reg_q_reg[21]/D u_jtag_regs/shift_reg_q_reg[22]/D u_jtag_regs/shift_reg_q_reg[23]/D u_jtag_regs/shift_reg_q_reg[24]/D}] 12
set_min_delay -from [get_ports {pi_io[*]}] -to [get_pins {u_jtag_regs/shift_reg_q_reg[17]/D u_jtag_regs/shift_reg_q_reg[18]/D u_jtag_regs/shift_reg_q_reg[19]/D u_jtag_regs/shift_reg_q_reg[20]/D u_jtag_regs/shift_reg_q_reg[21]/D u_jtag_regs/shift_reg_q_reg[22]/D u_jtag_regs/shift_reg_q_reg[23]/D u_jtag_regs/shift_reg_q_reg[24]/D}] -5
set_max_delay -datapath_only -from [get_pins {u_wire_matrix/out_q_reg[*]/C u_wire_matrix/t_q_reg[*]/C}] -to [get_ports {pi_io[*]}] 16.667

# LEDs: for the eye.
set_output_delay -clock pi_wire 0 [get_ports {led_o[*]}]
set_max_delay -datapath_only -from [get_clocks clk_chip] -to [get_ports {led_o[*]}] 33.333

# ---- JTAG

# Seven signals of BSCANE2, each into its own pair of flip-flops. jtag_sample uses the others only as they were before the
# edge of TCK that it has seen, so they have to arrive within a clock of each other.
set_max_delay -datapath_only -from [get_pins {u_bscan_host/TCK u_bscan_host/TDI u_bscan_host/SHIFT u_bscan_host/CAPTURE u_bscan_host/UPDATE u_bscan_host/SEL u_bscan_regs/SEL}] -to [get_pins {u_jtag_sample/u_sync/pin_q1_reg[*]/D}] 16.667
# TDO: it changes at most 7 clocks after the rise of TCK, and the TAP takes it at the fall or later.
set_max_delay -datapath_only -from [get_clocks clk_chip] -to [get_pins {u_bscan_host/TDO u_bscan_regs/TDO}] 16.667

# ---- Single levels that rise once

# LOCKED of the MMCM clears the two flip-flops of reset_sync at any moment, and the second one releases the reset in step.
# No constraint: for Vivado no path starts at LOCKED.
# EOS of STARTUPE2: it rises once, at the end of the configuration, into input_sync.
set_max_delay -datapath_only -from [get_pins u_startup/EOS] -to [get_pins {u_eos_sync/pin_q1_reg[*]/D}] 16.667

# ---- Synchronisers: both flip-flops side by side

set_property ASYNC_REG TRUE [get_cells {u_chip/u_input_sync/pin_q1_reg[*] u_chip/u_input_sync/pin_q2_reg[*]}]
set_property ASYNC_REG TRUE [get_cells {u_status_sync/pin_q1_reg[*] u_status_sync/pin_q2_reg[*]}]
set_property ASYNC_REG TRUE [get_cells {u_jtag_sample/u_sync/pin_q1_reg[*] u_jtag_sample/u_sync/pin_q2_reg[*]}]
set_property ASYNC_REG TRUE [get_cells {u_eos_sync/pin_q1_reg[*] u_eos_sync/pin_q2_reg[*]}]
set_property ASYNC_REG TRUE [get_cells {u_reset_sync/settle_q_reg u_reset_sync/release_q_reg}]
set_property ASYNC_REG TRUE [get_cells {u_chip/u_reset_sync/settle_q_reg u_chip/u_reset_sync/release_q_reg}]
