# Bitstream of the chip on the Acorn CLE-215+ with Vivado, without a project: the same sources, top and balls as build.sh.
# Usage, from any folder: vivado -mode batch -source fpga/acorn/vivado.tcl -tclargs [clk_div] [strategy]
#   clk_div   the clock of the chip is 1200 MHz / clk_div. Default 20: 60 MHz. timing.xdc is written for 20
#   strategy  one of those below. Default: base. The synthesis is kept and shared: run base first, then the others in parallel
# Output: fpga/build/vivado/d<clk_div>-<strategy>/ with the reports, summary.txt and, only if every check passes, the .bit.
# The reports of Vivado carry the name of the computer and its folders. summary.txt does not.

set here [file dirname [file normalize [info script]]]
set root [file normalize $here/../..]
set div      [expr {[llength $argv] > 0 ? [lindex $argv 0] : 20}]
set strategy [expr {[llength $argv] > 1 ? [lindex $argv 1] : "base"}]
set part xc7a200tfbg484-3
set_param general.maxThreads 4

# opt_design, place_design, phys_opt_design, route_design, phys_opt_design after the route
array set strategies {
   base     {Default     Default             Default           Default           Default}
   explore  {Explore     Explore             AggressiveExplore Explore           AggressiveExplore}
   netdelay {Explore     ExtraNetDelay_high  AggressiveExplore AggressiveExplore AggressiveExplore}
   postplace {Explore    ExtraPostPlacementOpt AggressiveExplore AggressiveExplore AggressiveExplore}
   spread   {Explore     AltSpreadLogic_high AggressiveExplore AggressiveExplore AggressiveExplore}
}
if {![info exists strategies($strategy)]} { error "strategies: [array names strategies]" }
lassign $strategies($strategy) do_opt do_place do_phys do_route do_post

set out $root/fpga/build/vivado/d$div-$strategy
set synth $root/fpga/build/vivado/d$div-synth.dcp
file mkdir $out
cd $out
set name quartet-acorn-vivado-d$div-$strategy
file delete $name.bit

# ---- Synthesis

if {$strategy eq "base" || ![file exists $synth]} {
   set list [open $root/src/files.f]
   set sources [lmap line [split [string trim [read $list]] \n] {string cat $root/src/ [string trim $line]}]
   close $list
   foreach module {acorn_pkg clock_gen jtag_sample jtag_spi jtag_regs wire_matrix pin_meter flash_guard top} {
      lappend sources $here/$module.sv
   }
   read_verilog -sv $sources
   read_xdc $here/acorn.xdc
   read_xdc $here/timing.xdc
   synth_design -top top -part $part -generic CLK_DIV=$div
   write_checkpoint -force $synth
} else {
   open_checkpoint $synth
}

# ---- Implementation

opt_design -directive $do_opt
place_design -directive $do_place
phys_opt_design -directive $do_phys
route_design -directive $do_route
if {[get_property SLACK [get_timing_paths -delay_type max]] < 0} { phys_opt_design -directive $do_post }
write_checkpoint -force routed.dcp

# ---- Reports

report_timing_summary -max_paths 10 -report_unconstrained -file timing.rpt
check_timing -verbose -file check_timing.rpt
report_timing -max_paths 20 -nworst 1 -file worst.rpt
report_exceptions -file exceptions.rpt
report_exceptions -ignored -file exceptions_ignored.rpt
report_clock_interaction -file clock_interaction.rpt
report_cdc -details -file cdc.rpt
report_methodology -file methodology.rpt
report_drc -file drc.rpt
report_utilization -file utilization.rpt
report_route_status -file route.rpt

# ---- Checks, in a file without the name of anybody

set summary [open summary.txt w]
set bad 0
proc say {text} { global summary; puts $summary $text; puts "SUMMARY $text" }
proc check {ok text} { global bad; say "[expr {$ok ? {ok  } : {FAIL}}] $text"; if {!$ok} { incr bad } }

say "clk_div $div, strategy $strategy, [lindex [split [version] \n] 0]"
set period [get_property PERIOD [get_clocks clk_chip]]
foreach clock [lsort [get_property NAME [get_clocks]]] {
   set line "clock $clock, period [get_property PERIOD [get_clocks $clock]] ns"
   foreach {type text} {max set-up min hold} {
      set path [get_timing_paths -quiet -delay_type $type -to [get_clocks $clock]]
      set slack [expr {[llength $path] ? [get_property SLACK $path] : {}}]
      append line ", worst $text slack into it [expr {$slack eq {} ? {none} : $slack}]"
   }
   say $line
}
set inside [get_timing_paths -delay_type max -from [get_clocks clk_chip] -to [get_clocks clk_chip]]
say "highest clock that this placement allows inside the chip: [format %.2f [expr {1000.0 / ($period - [get_property SLACK $inside])}]] MHz"
set setup [get_property SLACK [get_timing_paths -delay_type max]]
set hold  [get_property SLACK [get_timing_paths -delay_type min]]
check [expr {$setup >= 0}] "worst set-up slack $setup ns"
check [expr {$hold >= 0}] "worst hold slack $hold ns"

set file [open check_timing.rpt]
set text [read $file]
close $file
set found {}
foreach {all item count} [regexp -all -inline -line {^\d+\. checking (\S+) \((\d+)\)} $text] {
   if {$count > 0} { lappend found "$item $count" }
}
check [expr {[llength $found] == 0}] "check_timing finds nothing: [join $found {, }]"

# build.sh: four wires, four LEDs, and CS, MOSI, WP and HOLD of the flash. CCLK is not a ball of the design.
set drivers [lsort [get_property NAME [get_ports -filter {DIRECTION != IN}]]]
check [expr {[llength $drivers] == 12}] "[llength $drivers] balls can drive: $drivers"

# The balls, from a list of its own: an error in acorn.xdc may not pass here too. First those of the flash, which the guard protects.
set balls {
   flash_cs_n_o T19  flash_mosi_o P22  flash_miso_i R22  flash_wp_n_o P21  flash_hold_n_o R21
   pi_io[0] J2  pi_io[1] K2  pi_io[2] J5  pi_io[3] H5  led_o[0] G3  led_o[1] H3  led_o[2] G4  led_o[3] H4
}
set astray {}
foreach {port ball} $balls {
   set is [get_property PACKAGE_PIN [get_ports $port]]
   if {$is ne $ball} { lappend astray "$port is on $is and not on $ball" }
}
foreach port [get_property NAME [get_ports]] {
   set is [get_property PACKAGE_PIN [get_ports $port]]
   if {![dict exists $balls $port] && $is in [dict values $balls]} { lappend astray "$port is on $is" }
}
check [expr {[llength $astray] == 0}] "13 balls as in the list, and nothing else on them: [join $astray {, }]"

# report_cdc looks only at sources with a clock. So here, in the routed netlist: where each asynchronous source ends, and
# whether the two flip-flops of each synchroniser are alone, marked, and in one slice.
set strays {}
set ends 0
foreach {sources pattern} {
   {u_bscan_host/TCK u_bscan_host/TDI u_bscan_host/SHIFT u_bscan_host/CAPTURE u_bscan_host/UPDATE u_bscan_host/SEL u_bscan_regs/SEL}
      {^u_jtag_sample/u_sync/pin_q1_reg\[\d+\]/D$}
   {u_startup/EOS}             {^u_eos_sync/pin_q1_reg\[0\]/D$}
   {u_clock_gen/u_mmcm/LOCKED} {^u_reset_sync/(settle|release)_q_reg/CLR$}
   {flash_miso_i}              {^u_chip/u_input_sync/pin_q1_reg\[15\]/D$}
   {pi_io[0] pi_io[1] pi_io[2] pi_io[3]}
      {^(u_chip/u_input_sync/pin_q1_reg\[\d+\]|u_status_sync/pin_q1_reg\[\d+\]|u_jtag_regs/shift_reg_q_reg\[(1[7-9]|2[0-4])\])/D$}
} {
   foreach source $sources {
      set start [expr {[string match */* $source] ? [get_pins $source] : [get_ports $source]}]
      foreach end [all_fanout -flat -endpoints_only $start] {
         if {"$end" eq $source} { continue }
         incr ends
         if {![regexp $pattern $end]} { lappend strays "$source $end" }
      }
   }
}
check [expr {$ends > 0 && [llength $strays] == 0}] "$ends ends of asynchronous sources, all declared: $strays"
set pairs 0
set apart {}
foreach one [get_cells -hierarchical -regexp {.*/pin_q1_reg\[\d+\]}] {
   set loads [get_pins -leaf -of_objects [get_nets -of_objects [get_pins $one/Q]] -filter {DIRECTION == IN}]
   set two [string map {pin_q1 pin_q2} $one]
   incr pairs
   if {"$loads" ne "$two/D" || ![get_property ASYNC_REG $one] || ![get_property ASYNC_REG [get_cells $two]]
       || [get_property LOC $one] ne [get_property LOC [get_cells $two]]} { lappend apart $one }
}
check [expr {$pairs > 0 && [llength $apart] == 0}] "$pairs synchronisers, each with both flip-flops in one slice: $apart"
set routed [report_route_status -return_string]
check [regexp {nets with routing errors\.*\s*:\s+0 :} $routed] "no net with a routing error"
set used [report_utilization -return_string]
foreach kind {{Slice LUTs} {  LUT as Memory} {Slice Registers} {  Register as Latch} {Block RAM Tile} DSPs} {
   regexp -line "^\\| $kind +\\| +(\\S+) \\|.*\\| +(\\S+) \\|$" $used all count percent
   say "[string trim $kind]: $count, $percent %"
}

if {$bad == 0} {
   write_bitstream -force $name.bit
   write_verilog -force -mode funcsim $name.netlist.v
   say "bitstream $name.bit"
} else {
   say "$bad checks fail: no bitstream"
}
close $summary
exit [expr {$bad > 0}]
