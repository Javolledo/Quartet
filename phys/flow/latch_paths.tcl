# latch_paths.tcl: worst paths that go through a configuration latch. Called by latch_check.sh.
#
# The STA of the flow does not have them: the gate of these latches is data, not a clock, and OpenSTA
# starts nothing at their Q. Here the latch is transparent, as in the clock of the write:
#   flip-flop -> GATE or D -> Q -> logic -> flip-flop, output port or memory
# must fit in one clock (setup), and must not be too short (hold). LIB has the library of latch_paths.py.
# Pessimistic: it also counts the closing edge of the gate, which does not change Q.
# All the latches count, also CFG, the words of the eFPGA, although docs/spec.md does not define its outputs until
# four clocks after the write. LATCHES is their number in the netlist: another number here is a failure.
# A generated clock in the gates is no substitute: OpenSTA then starts at the
# gate, loses the data that comes after it, and showed +1.29 ns where this script has -0.13 ns.
set P $::env(PDK_ROOT)/ihp-sg13cmos5l/libs.ref
set corners {slow slow_1p08V_125C slow_1p08V_125C typ typ_1p20V_25C typ_1p20V_25C fast fast_1p32V_m40C fast_1p32V_m55C}
define_corners slow typ fast
foreach {n std ram} $corners {
  read_liberty -corner $n $::env(LIB)/sg13cmos5l_stdcell_$std.lib
  read_liberty -corner $n $P/sg13cmos5l_sram/lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_$ram.lib
}
read_db $::env(ODB)
source $::env(SDC)
set_propagated_clock [all_clocks]
foreach {n std ram} $corners { read_spef -corner $n $::env(SPEF) }

set regs {CFG u_fabric PSEL u_psel DIV u_div MID u_mid SYNC u_sync POLY u_poly SEED u_seed PIN u_pins GROUP u_group MEMGRP u_memgrp IRQEN u_irqen}
array set of {}
set q {}
set latches 0
set block [ord::get_db_block]
foreach inst [$block getInsts] {       ;# by the kind of cell: the latches are dlh* and dll*, and dlygate is a buffer
  if {![regexp {_dl[hl]} [[$inst getMaster] getName]]} continue
  set f [$inst getName]
  set k other
  foreach {r s} $regs { if {[string first $s $f] >= 0} { set k $r; break } }
  foreach o {Q Q_N} {
    set t [$inst findITerm $o]
    if {$t ne "NULL" && [$t getNet] ne "NULL"} { lappend of($k) [get_pins $f/$o]; lappend q [get_pins $f/$o] }
  }
  incr latches
}
if {![array size of]} { puts "latch paths: this design has no latches"; exit 0 }

# A flip-flop by the net of its output, a port or a memory pin by its name
proc name {pin} {
  set full [get_full_name $pin]
  set i [string last / $full]
  if {$i < 0} { return $full }
  set inst [$::block findInst [string range $full 0 [expr {$i - 1}]]]
  if {$inst eq "NULL" || ![regexp {_s?dfrbp} [[$inst getMaster] getName]]} { return $full }
  foreach p {Q Q_N} { set t [$inst findITerm $p]; if {$t ne "NULL" && [$t getNet] ne "NULL"} { return [string map {\\ {}} [[$t getNet] getName]] } }
  return $full
}
set failed 0
puts "latch paths: through $latches latches, transparent; the netlist has $::env(LATCHES)"
if {$latches != $::env(LATCHES)} { incr failed }
foreach {n std ram} $corners {
  foreach {k d} {setup max hold min} {
    set w 1e9; set from -; set to -
    foreach p [find_timing_paths -through $q -path_delay $d -corner $n] {
      set s [get_property $p slack]
      if {$s < $w} { set w $s; set from [name [get_property $p startpoint]]; set to [name [get_property $p endpoint]] }
    }
    if {$w == 1e9} { puts "  $n $k: no path found"; incr failed; continue }
    set bad 0
    if {$w < 0} { incr failed; set bad [llength [find_timing_paths -through $q -path_delay $d -corner $n -slack_max 0 -group_path_count 5000]] }
    puts [format "  %-4s %-5s %8.3f ns, %d endpoints below 0   %s -> %s" $n $k $w $bad $from $to]
  }
}
foreach {n kind d} {slow setup max fast hold min} {
  foreach k [lsort [array names of]] {
    set w 1e9; set bad 0; set from -; set to -
    foreach p [find_timing_paths -through $of($k) -path_delay $d -corner $n -group_path_count 3000] {
      set s [get_property $p slack]
      if {$s < 0} { incr bad }
      if {$s < $w} { set w $s; set from [name [get_property $p startpoint]]; set to [name [get_property $p endpoint]] }
    }
    puts [format "  %s %-5s %-6s %4d bits %8.3f ns, %d endpoints below 0   %s -> %s" $n $kind $k [llength $of($k)] $w $bad $from $to]
  }
}
if {[info exists ::env(PATHS)]} { report_checks -through $q -path_delay max -corner slow -fields {slew cap fanout} -digits 3 -group_path_count $::env(PATHS) }
puts [expr {$failed ? "LATCH PATHS FAILED" : "LATCH PATHS PASSED"}]
exit [expr {$failed > 0}]
