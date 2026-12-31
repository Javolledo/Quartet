// Messages of four words, 1 % off and with edges that move. The gap has a level of its own.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, r, n, bad = 0;  reg [16:0] x;  real h;
   task half(input v); begin pad[0] = v; #(h - 15 + $urandom_range(0, 30)); end endtask
   initial begin
      div = 30;  mid = 15;  msb = 1;  rx_nb = 15;  start;  #3000;
      for (r = 0; r < 6; r = r + 1) begin
         h = r[0] ? 505.0 : 495.0;  ne0 = 0;  nd = 0;  ng = 0;  gw = 0;
         for (i = 0; i < 4; i = i + 1) begin
            x[16:1] = (r == 2) ? 16'h0000 : (r == 3) ? 16'hffff : $urandom;  x[0] = ~^x[16:1];
            for (k = 0; k < 6; k = k + 1) half((k < 3) ^ (i > 0));
            for (k = 0; k < 34; k = k + 1) half(x[16 - k/2] ^ k[0]);
            for (k = 0; k < 17; k = k + 1) put(x[16 - k]);
            #1 if (ev[1] !== (i > 0)) bad = bad + 1;
         end
         pad[0] = 0;  #4000;                    // around each sync there are short words: the parity and what is left of the sync. A word of 16 bits is always data
         at[gw] = ng;  n = 0;
         for (i = 0; i < gw; i = i + 1) if (at[i+1] - at[i] == 16) begin
            for (k = 0; k < 16; k = k + 1) if (got[at[i] + k] !== d[17*n + k]) bad = bad + 1;
            n = n + 1;
         end
         check(n == 4, "four words");
         check(bad == 0, "words received");
      end
      finish("mlong_rx");
   end
endmodule
