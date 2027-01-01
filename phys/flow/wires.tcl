# wires.tcl: worst slacks in three corners, of the normal paths and of those through the latches, with the wires of SPEF. Called by wires.sh.
# LIB has the library of latch_paths.py: the latches are transparent.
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
set q {}
foreach i [[ord::get_db_block] getInsts] { if {[regexp {_dl[hl]} [[$i getMaster] getName]]} { lappend q [get_pins [$i getName]/Q] } }
proc worst {args} {
  set w 1e9
  foreach p [find_timing_paths {*}$args] { set s [get_property $p slack]; if {$s < $w} { set w $s } }
  if {$w == 1e9} { return "-" }
  return [format %.3f $w]
}
foreach {n std ram} $corners {
  foreach d {max min} { if {[llength $q]} { set latch($n,$d) [worst -through $q -path_delay $d -corner $n] } else { set latch($n,$d) "-" } }
}
if {[llength $q]} { set_false_path -through $q }      ;# from here on, all the other paths
foreach {n std ram} $corners {
  set r {}
  foreach d {max min} { lappend r [worst -path_delay $d -corner $n] }
  lappend r $latch($n,max) $latch($n,min)
  set note ""
  foreach k {slew capacitance} {
    # By a file, empty without violations: with_output_to_variable does not see $k and hides the error
    report_check_types -max_$k -violators -corner $n -digits 4 > $::env(SPEF).$n.$k
    set f [open $::env(SPEF).$n.$k]; set x [read $f]; close $f
    set bad [regexp -all -inline -line {^(\S+) +([-\d.]+) +([-\d.]+) +[-\d.]+ \(VIOLATED\)} $x]
    lappend r [expr {[llength $bad] / 4}]
    if {[llength $bad]} { append note "  $k of [lindex $bad 1]: [lindex $bad 3], limit [lindex $bad 2] [expr {$k eq "slew" ? "ns" : "pF"}]" }
  }
  puts [format "  wires %s     %-5s %9s%9s%13s%12s%6s%5s%s" $::env(K) $n {*}$r $note]
}
