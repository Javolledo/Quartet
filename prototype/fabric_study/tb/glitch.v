// Pulses shorter than 14 samples must disappear, and longer than 17 must pass.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, w;  reg lv = 0, was;
   always @(po[0]) if (run) n = n + 1;
   initial begin
      div = 4;  mid = 2;  start;  #2000 n = 0;
      for (i = 0; i < 40; i = i + 1) begin
         was = po[0];
         w = 1 + $urandom_range(0, 12);  pad[0] = ~lv;  repeat (4*w) @(posedge clk);  #1 pad[0] = lv;  repeat (100) @(posedge clk);
         check(po[0] === was && n == i, "glitch removed");
         lv = ~lv;  #1 pad[0] = lv;  repeat (4*17 + 6) @(posedge clk);  check(po[0] === lv && n == i + 1, "level passed");
      end
      check(ne0 == 20 && ne1 == 20, "clean edges");
      finish("glitch");
   end
endmodule
