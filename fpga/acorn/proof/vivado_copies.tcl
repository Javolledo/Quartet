# The good guard and each spoiled copy of guard.py, alone, through the synthesis of Vivado: netlists for built.py --copies.
#   python fpga/acorn/proof/guard.py --write fpga/build/copies
#   vivado -mode batch -source fpga/acorn/proof/vivado_copies.tcl -tclargs fpga/build/copies
#   python fpga/acorn/proof/built.py --copies fpga/build/copies
set_param general.maxThreads 4
foreach source [lsort [glob [lindex $argv 0]/*.sv]] {
   read_verilog -sv $source
   synth_design -mode out_of_context -top flash_guard -part xc7a200tfbg484-3
   opt_design
   write_verilog -force -mode funcsim [file rootname $source].v
   close_project
}
puts "COPIES done"
