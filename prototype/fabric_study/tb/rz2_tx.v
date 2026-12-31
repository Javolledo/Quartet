// Words of 32 bits: each half of a bit has the right line active, and the number of ones of the word is odd.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0, ones, high;  reg [31:0] w [0:5];  reg b;
   initial begin
      div = 16;  mid = 8;  start;
      for (i = 0; i < 6; i = i + 1) begin
         w[i] = $urandom;
         fork
            record(68, 8, 3);
            begin word(w[i][15:0], 16, 0); word(w[i][30:16], 15, 0); word(0, 1, 1); end
         join
         ones = 0;
         for (k = 0; k < 32; k = k + 1) begin
            b = rec[2*k][0];  ones = ones + b;
            if (rec[2*k][1:0] !== {~b, b} || rec[2*k+1][1:0] !== 0 || (k < 31 && b !== w[i][k])) bad = bad + 1;
         end
         for (k = 64; k < 68; k = k + 1) if (rec[k][1:0] !== 0) bad = bad + 1;
         if (ones % 2 != 1) bad = bad + 1;
         sent;  #500;
      end
      check(bad == 0, "words sent");
      finish("rz2_tx");
   end
endmodule
