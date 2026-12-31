"""The prototype block with only its configuration latches replaced by qf_cfgbit: module fabric_hyb.

Everything else stays RTL and is synthesised to library cells. The bit lines carry the inverse of cfg_d, so
that Q equals the data written; the bits have no reset, so the block that uses this must hold the outputs
(and its own registers) until the configuration is complete.
Usage: python3 hyb.py <fabric.v of the prototype> <out.v>
"""
import sys

s = open(sys.argv[1]).read()
old = "sg13cmos5l_dlhrq_1 u (.GATE(cfg_we[i/16]), .D(cfg_d[i%16]), .RESET_B(rst_n), .Q(c[i]));"
new = "qf_cfgbit u (.BL(blb[i%16]), .WL(wl[i/16]), .WLB(wlb[i/16]), .Q(c[i]));"
decl = "   wire [TB-1:0] c;"
assert s.count(old) == 1 and s.count(decl) == 1 and s.count("module fabric (") == 1, "the prototype changed: update hyb.py"
s = s.replace(old, new).replace("module fabric (", "module fabric_hyb (")
s = s.replace(decl, decl + "\n   wire [15:0] blb = ~cfg_d;\n   wire [34:0] wl = cfg_we, wlb = ~cfg_we;")
# the instance sits in the SYNTHESIS branch of the prototype: select it here, whatever the tool defines
open(sys.argv[2], "w").write("`define SYNTHESIS\n" + s + "`undef SYNTHESIS\n")
