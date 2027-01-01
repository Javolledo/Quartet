# latch_check.tcl: checks the configuration latches, which the STA of the flow does not time
# because their gates have no clock. Called by latch_check.sh.
#
# Contract (src/tech/cfg_word.sv): the gate comes straight from a flip-flop and is high for one
# clock; the data comes from flip-flops that change with the gate's one and keep their value in
# that clock and in the next HOLD_CLOCKS ones. This script measures what the layout leaves of it:
#   setup  T + earliest closing - latest data            minus the setup of the latch
#   hold   HOLD_CLOCKS x T + earliest data - latest closing     minus its hold
#   pulse  T + earliest fall of the gate - latest rise   minus its minimum width
# It cannot see whether the RTL keeps the data: with HOLD_CLOCKS=0 it shows what happens if not.
set P $::env(PDK_ROOT)/ihp-sg13cmos5l/libs.ref
set T $::env(PERIOD)
set H $::env(HOLD_CLOCKS)
# Worst value in the Liberty tables of sg13cmos5l_dlhrq_1 (setup 0.55, hold 0.32, pulse 4.14 with a slew
# of 2.5 ns), plus the 0.25 ns of clock uncertainty of the flow
array set need {setup 0.80 hold 0.57 pulse 4.39}
set corners {slow slow_1p08V_125C slow_1p08V_125C typ typ_1p20V_25C typ_1p20V_25C fast fast_1p32V_m40C fast_1p32V_m55C}
define_corners slow typ fast
foreach {n std ram} $corners {
  read_liberty -corner $n $P/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_$std.lib
  read_liberty -corner $n $P/sg13cmos5l_sram/lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_$ram.lib
}
read_db $::env(ODB)
create_clock -name clk -period $T [get_ports clk]
set_propagated_clock clk
set_timing_derate -early 0.95
set_timing_derate -late 1.05
if {[info exists ::env(SPEF)]} {
  foreach {n std ram} $corners { read_spef -corner $n $::env(SPEF) }
  puts "wires: extracted"
} else {
  set_wire_rc -signal -layers "Metal2 Metal3 Metal4"
  set_wire_rc -clock -layers "Metal2 Metal3 Metal4"
  estimate_parasitics -placement
  puts "wires: ESTIMATED from the placement"
}

set latches {}
foreach inst [[ord::get_db_block] getInsts] { if {[regexp {_dl[hl]} [[$inst getMaster] getName]]} { lappend latches [get_cells [$inst getName]] } }
puts "latches: [llength $latches], the netlist has $::env(LATCHES)"
if {[llength $latches] != $::env(LATCHES)} { puts "LATCH CHECK FAILED"; exit 1 }
if {![llength $latches]} { puts "LATCH CHECK: nothing to check, this design has no latches"; exit 0 }

# --- 1. each gate: one flip-flop, and only buffers or inverters behind it (traced in the database)
set block [ord::get_db_block]
set bad 0
array set drivers {}
foreach inst [$block getInsts] {
  if {![regexp {_dl(h|l)} [[$inst getMaster] getName]]} continue
  set net [[$inst findITerm GATE] getNet]
  while 1 {
    set out [$net getFirstOutput]
    if {$out eq "NULL"} { set kind "no driver"; break }
    set from [$out getInst]
    set kind [[$from getMaster] getName]
    if {![regexp {_(buf|inv|dlygate|sighold)} $kind]} break
    set net [[$from findITerm A] getNet]
  }
  if {[regexp {_s?dfrbp} $kind]} { set drivers([$from getName]) 1 } else {
    incr bad
    if {$bad <= 5} { puts "BAD GATE [$inst getName]: driven by $kind" }
  }
}
puts "gates that are not one flip-flop plus buffers: $bad; flip-flops that drive gates: [array size drivers]"

# --- 2. arrivals
proc arrival {pin scene} { ;# earliest rise, latest rise, earliest fall, latest fall after the clock edge
  global x arr_pin arr_scene
  set arr_pin $pin; set arr_scene $scene
  with_output_to_variable x { report_arrival -scene $::arr_scene -digits 4 $::arr_pin }
  if {![regexp {\(clk \^\) r ([-\d.]+):([-\d.]+) f ([-\d.]+):([-\d.]+)} $x -> a b c d]} { return {} }
  return [list $a $b $c $d]
}
set failed $bad
foreach {n std ram} $corners {
  foreach k {setup hold pulse} { set worst($k) 1e9; set where($k) - }
  set missing 0
  foreach l $latches {
    set name [get_full_name $l]
    set g [arrival [get_pins $name/GATE] $n]
    set d [arrival [get_pins $name/D] $n]
    if {$g eq {} || $d eq {}} { incr missing; continue }
    lassign $g gr0 gr1 gf0 gf1
    lassign $d dr0 dr1 df0 df1
    set m(setup) [expr {$T + $gf0 - max($dr1, $df1)}]
    set m(hold)  [expr {$H * $T + min($dr0, $df0) - $gf1}]
    set m(pulse) [expr {$T + $gf0 - $gr1}]
    foreach k {setup hold pulse} { if {$m($k) < $worst($k)} { set worst($k) $m($k); set where($k) $name } }
  }
  puts "$n: latches without arrivals $missing"
  incr failed $missing
  foreach k {setup hold pulse} { puts [format "  %-6s %8.3f ns before the cell's own requirement   %s" $k $worst($k) $where($k)]
    if {$worst($k) < $need($k)} { incr failed; puts "  ^^^ below the $need($k) ns that this check asks for" }
  }
}
puts [expr {$failed ? "LATCH CHECK FAILED" : "LATCH CHECK PASSED"}]
exit [expr {$failed > 0}]
