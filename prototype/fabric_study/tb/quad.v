// A shaft that turns at random. The sum of the steps must follow the position. Then a double change and an index pulse.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, pos = 0, sum = 0, steps = 0;  reg dir;
   always @(posedge clk) if (run && u_lu.s[5]) begin sum = sum + (u_lu.s[4] ? 1 : -1); steps = steps + 1; end
   initial begin
      rx_nb = 0;  start;  steps = 0;  sum = 0;
      for (i = 0; i < 600; i = i + 1) begin
         if (i % 7 == 0) dir = $urandom;
         pos = pos + (dir ? 1 : -1);
         case (pos & 3) 0: pad[1:0] = 0; 1: pad[1:0] = 1; 2: pad[1:0] = 3; default: pad[1:0] = 2; endcase
         #(40 + $urandom_range(0, 100));
         if (i % 50 == 49) begin #100 check(sum == pos, "position"); end
      end
      check(steps == 600 && ne0 == 0, "number of steps");
      pad[1:0] = ~pad[1:0];  #200 check(ne0 == 1 && steps == 600, "missed step");
      pad[2] = 1;  #100 pad[2] = 0;  #100 check(ne1 == 1, "index");
      finish("quad");
   end
endmodule
