// Three words against the expected waveform: sync of three and three halves, Manchester, odd parity.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0;  reg [15:0] w [0:2];  reg [16:0] x;  reg lv;
   initial begin
      div = 10;  mid = 5;  msb = 1;  start;  for (i = 0; i < 3; i = i + 1) w[i] = $urandom;
      check(l[1:0] == 0, "quiet before");
      fork
         record(124, 10, 5);
         for (i = 0; i < 3; i = i + 1) begin word(i == 0 ? 6'b111000 : 6'b000111, 6, 1); word(w[i], 16, 0); word(0, 1, 2); end
      join
      for (i = 0; i < 3; i = i + 1) begin
         x = {w[i], ~^w[i]};
         for (k = 0; k < 40; k = k + 1) begin
            lv = (k < 6) ? ((k < 3) ^ (i > 0)) : x[16 - (k-6)/2] ^ k[0];
            if (rec[40*i + k][1:0] !== {~lv, lv}) bad = bad + 1;
         end
      end
      check(bad == 0, "waveform");  check(rec[121][1:0] == 0, "quiet after");
      finish("mlong_tx");
   end
endmodule
