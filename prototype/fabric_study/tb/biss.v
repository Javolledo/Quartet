// BiSS-C encoder with a line delay: acknowledge, start, data bit of the register channel, and 32 bits.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, r, n = 0;  reg [63:0] q;
   always @(posedge po[0]) if (run) begin #45 pad[0] = (n < 64) ? q[63 - n] : 1'b1; n = n + 1; end
   initial begin
      pad = 1;  div = 12;  mid = 6;  msb = 1;  rx_nb = 7;  idle = 1;  start;
      for (r = 0; r < 5; r = r + 1) begin
         rx_en = 0;  #100 rx_en = 1;  ng = 0;  ne0 = 0;  nd = 0;  n = 0;
         put_random(32);  q = 64'hffffffffffffffff;
         q[63] = 1;  for (i = 0; i < 2 + r; i = i + 1) q[62 - i] = 0;   // encoder busy for a time that changes
         q[60 - r] = 1;  for (i = 0; i < 32; i = i + 1) q[59 - r - i] = d[i];
         word(0, 16, 0);  word(0, 16, 0);  word(0, 16, 0);  #100 sent;  #100 pad[0] = 1;  #2000;
         check_got(0, 32, "position");  check(ne0 == 1, "event of the start bit");  check(po[0] === 1, "clock idle high");
      end
      finish("biss");
   end
endmodule
