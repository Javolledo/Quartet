/// sta-blackbox
// Functional models of the hand-drawn cells. The line above tells the timing analyser of LibreLane to
// take the cells from the Liberty file and not to read this one as a netlist.
`timescale 1ns/10ps

// Configuration bit: a latch that is open while WL is high and WLB low. Q is the inverse of what BL wrote.
// No reset: Q is unknown until the first write.
`celldefine
module qf_cfgbit (BL, Q, WL, WLB
`ifdef USE_POWER_PINS
   , VDD, VSS
`endif
   );
`ifdef USE_POWER_PINS
   inout VDD, VSS;
`endif
   input BL, WL, WLB;
   output Q;
   reg x;
   always @(BL or WL or WLB) if (WL && !WLB) x = BL;
   assign Q = ~x;
endmodule
`endcelldefine

// 16:1 multiplexer of transmission gates: Y = I[{S3,S2,S1,S0}]. It does not restore the level and it conducts
// in both directions; the model is the logic function only. The second level is drawn in two halves with
// one select pin each: S1A serves I0..I7 and S1B serves I8..I15. Drive both with the same signal.
`celldefine
module qf_mux16 (S0, S1A, S1B, S2, S3, I0, I1, I2, I3, I4, I5, I6, I7, I8, I9, I10, I11, I12, I13, I14, I15, Y
`ifdef USE_POWER_PINS
   , VDD, VSS
`endif
   );
`ifdef USE_POWER_PINS
   inout VDD, VSS;
`endif
   input S0, S1A, S1B, S2, S3, I0, I1, I2, I3, I4, I5, I6, I7, I8, I9, I10, I11, I12, I13, I14, I15;
   output Y;
   wire [15:0] i = {I15, I14, I13, I12, I11, I10, I9, I8, I7, I6, I5, I4, I3, I2, I1, I0};
   assign Y = i[{S3, S2, S3 ? S1B : S1A, S0}];
endmodule
`endcelldefine
