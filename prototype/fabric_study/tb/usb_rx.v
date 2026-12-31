// A sender with NRZI and stuffing, 1 % too fast and then too slow, with edges that move.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, r;  real bt;
   task level(input b); begin if (!b) pad[0] = ~pad[0]; #(bt - 10 + $urandom_range(0, 20)); end endtask
   initial begin
      pad = 1;  div = 40;  mid = 20;  sync_en = 1;  sync_pat = 8'h80;  start;
      for (r = 0; r < 2; r = r + 1) begin
         bt = r ? 660.0 : 673.4;  nd = 0;  ng = 0;  rx_en = 0;  #200 rx_en = 1;
         repeat (7) put(0);  put(1);  put_random(60);  repeat (20) put(1);  put_random(180);  k = 0;
         for (i = 0; i < nd; i = i + 1) begin
            level(d[i]);  k = d[i] ? k + 1 : 0;
            if (k == 6) begin level(0); k = 0; end
         end
         #2000 check_got(8, 256, "bits received");
      end
      finish("usb_rx");
   end
endmodule
