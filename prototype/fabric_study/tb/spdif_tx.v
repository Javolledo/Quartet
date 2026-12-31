// Subframes with the three preambles, decoded from the edges of the line. The number of ones from the preamble to the parity is even.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0, ones;  reg p, a, b;  reg [7:0] pre [0:2];  reg [31:0] w [0:5];
   initial begin                                // edges of each half: B = 11101000, M = 11100010, W = 11100100 as levels after a 0
      pre[0] = 8'b0011_1001;  pre[1] = 8'b1001_1001;  pre[2] = 8'b0101_1001;   // LSB first: 1,0,0,1,1,1,0,0 and so on
      div = 8;  mid = 4;  start;
      for (i = 0; i < 6; i = i + 1) w[i] = $urandom;
      fork
         record(6*64, 8, 8 + 3);
         for (i = 0; i < 6; i = i + 1) begin word(pre[i%3], 8, 1); word(w[i][15:0], 16, 0); word(w[i][26:16], 11, 0);  word(0, 1, 2); end
      join
      p = 0;
      for (i = 0; i < 6; i = i + 1) begin
         for (k = 0; k < 8; k = k + 1) begin if ((rec[64*i + k][0] ^ p) !== pre[i%3][k]) bad = bad + 1; p = rec[64*i + k][0]; end
         ones = 0;
         for (k = 0; k < 28; k = k + 1) begin
            a = rec[64*i + 8 + 2*k][0];  b = rec[64*i + 9 + 2*k][0];
            if (a === p) bad = bad + 1;
            if (k < 27 && (a ^ b) !== w[i][k]) bad = bad + 1;
            ones = ones + (a ^ b);  p = b;
         end
         if (ones % 2 != 0) bad = bad + 1;
      end
      check(bad == 0, "subframes");
      finish("spdif_tx");
   end
endmodule
