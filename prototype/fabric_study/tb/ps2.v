// PS/2 keyboard ten times faster than real, with glitches on the clock. Frames of 11 bits in, and a command out.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0;  reg [10:0] out;  reg dk = 1;  wire dat = po[0] & dk;  reg ck = 1;
   always @* pad[1:0] = {dat, ck};
   task fall; begin ck = 0; #1000 ck = 1; #150 ck = 0; #120 ck = 1; #150 ck = 0; #2000; end endtask
   initial begin
      pad = 3;  div = 15;  mid = 7;  rx_nb = 10;  idle = 1;  start;
      #2000 tag = 1;  #1000 tag = 0;  ng = 0;
      for (k = 0; k < 6; k = k + 1) begin
         put(0);  put_random(9);  put(1);
         for (i = 0; i < 11; i = i + 1) begin dk = d[11*k + i]; #1500 fall; ck = 1; #2000; end
         dk = 1;  #3000;
      end
      check_got(0, 66, "frames received");
      word({5'b0, 1'b1, 10'b0_1110_1101_0}, 11, 0);   // start, data, parity, stop
      #500 for (i = 0; i < 11; i = i + 1) begin #1500 out[i] = dat; fall; ck = 1; #2000; end
      check(out == {1'b1, 10'b0_1110_1101_0}, "command sent");
      finish("ps2");
   end
endmodule
