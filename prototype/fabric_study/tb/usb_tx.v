// NRZI with bit stuffing against a reference encoder that works on whole bits.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n, k, bad;  reg lv;  reg ref_l [0:2047];
   initial begin
      div = 8;  mid = 4;  start;
      put_random(100);  repeat (30) put(1);  put_random(190);
      n = 0;  k = 0;  lv = 1;
      for (i = 0; i < nd; i = i + 1) begin
         if (!d[i]) lv = ~lv;
         ref_l[n] = lv;  n = n + 1;  k = d[i] ? k + 1 : 0;
         if (k == 6) begin lv = ~lv; ref_l[n] = lv; n = n + 1; k = 0; end
      end
      fork record(n, 8, 8 + 3); send(0, nd, 0); join   // the function decides at the end of each bit, one bit later
      bad = 0;  for (i = 0; i < n; i = i + 1) if (rec[i][0] !== ref_l[i]) bad = bad + 1;
      check(n > nd + 5 && bad == 0, "NRZI and stuffing");
      finish("usb_tx");
   end
endmodule
