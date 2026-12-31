// The test of quad with short glitches on both inputs.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, pos = 0, sum = 0, steps = 0;  reg dir;
   always @(posedge clk) if (run && u_lu.s[5]) begin sum = sum + (u_lu.s[4] ? 1 : -1); steps = steps + 1; end
   initial begin
      div = 4;  mid = 2;  start;  steps = 0;  sum = 0;
      for (i = 0; i < 400; i = i + 1) begin
         if (i % 7 == 0) dir = $urandom;
         pos = pos + (dir ? 1 : -1);
         case (pos & 3) 0: pad[1:0] = 0; 1: pad[1:0] = 1; 2: pad[1:0] = 3; default: pad[1:0] = 2; endcase
         #350 pad[0] = ~pad[0];  #100 pad[0] = ~pad[0];  #300 pad[1] = ~pad[1];  #100 pad[1] = ~pad[1];  #300;
         if (i % 50 == 49) check(sum == pos, "position");
      end
      check(steps == 400 && ne0 == 0, "number of steps");
      pad[1:0] = ~pad[1:0];  #600 check(ne0 == 1 && steps == 400, "missed step");
      finish("quad_filter");
   end
endmodule
