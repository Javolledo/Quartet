// I2S: a codec that latches the word select and the data at the rising edge, and sends its own samples at the falling one.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, bad = 0, k = 0;  reg w = 0;  reg [15:0] sh = 0, a [0:63], b [0:63], o;  integer na = 0;
   always @(posedge po[0]) begin                // the word that ends one clock after the word select changes
      sh = {sh[14:0], po[2]};
      if (po[1] != w) begin a[na] = sh; na = na + 1; end
      w = po[1];
   end
   reg wf = 0;  integer nb2 = 0, left = 0;
   always @(negedge po[0]) begin                // codec output: MSB one clock after the change, which it misses in the first word
      if (left > 0) begin left = left - 1; #10 pad[0] = b[nb2-1][left]; end
      if (po[1] != wf) begin left = 16; nb2 = nb2 + 1; end
      wf = po[1];
   end
   reg [15:0] s [0:15];
   initial begin
      for (i = 0; i < 64; i = i + 1) b[i] = $urandom;
      div = 8;  mid = 4;  msb = 1;  start;
      for (i = 0; i < 12; i = i + 1) begin s[i] = $urandom; word(s[i], 16, {3'b0, ~i[0]}); end
      #100 sent;  #200;
      for (i = 0; i < 11; i = i + 1) if (a[i+1] !== s[i]) bad = bad + 1;
      check(na >= 12 && bad == 0, "samples sent");
      bad = 0;  k = 0;  while (k < gw && at[k+1] - at[k] != 16) k = k + 1;      // the first word may be short
      while (k < gw && {got[at[k]], got[at[k]+1], got[at[k]+2], got[at[k]+3], got[at[k]+4], got[at[k]+5]} !== b[1][15:10]) k = k + 1;
      check(gw >= k + 7, "first sample found");
      for (i = 0; i < 16*7; i = i + 1) if (got[at[k + i/16] + i%16] !== b[1 + i/16][15 - i%16]) bad = bad + 1;
      check(bad == 0, "samples received");
      finish("i2s_ctrl");
   end
endmodule
