// Two frames of 32 bits and a repeat, 20 times faster than real, with a clock 3 % off.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, r;  real u;
   task mark(input integer a, input integer b); begin pad[0] = 0; #(a*u) pad[0] = 1; #(b*u); end endtask   // units of 281 us
   initial begin
      pad = 1;  div = 42;  mid = 21;  rx_nb = 15;  start;  #60000;
      for (r = 0; r < 2; r = r + 1) begin
         u = r ? 721.0 : 679.0;  ng = 0;  gw = 0;  nd = 0;  ne0 = 0;  ne1 = 0;
         mark(32, 16);  put_random(32);
         for (i = 0; i < 32; i = i + 1) mark(2, d[i] ? 6 : 2);
         mark(2, 140);
         check_got(0, 32, "frame received");  check(ne0 == 2, "the pause and the start");  check(ne1 == 0, "no repeat yet");
         mark(32, 8);  mark(2, 140);  check(ne1 == 1, "repeat");
      end
      finish("nec_rx");
   end
endmodule
