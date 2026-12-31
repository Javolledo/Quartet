// Two frames that share a flag, against reference framing.
`timescale 1ns/1ps
module tb;
`include "common.vh"
`include "hdlc_ref.vh"
   integer i, bad = 0;
   initial begin
      div = 8;  mid = 4;  start;
      put_random(64);  repeat (16) put(1);  put_random(48);
      flag;  stuffed(0, 80);  flag;  stuffed(80, 48);  flag;
      fork record(ns + 3, 8, 4); begin word(16'h7E, 8, 1); send(0, 80, 0); word(16'h7E, 8, 1); send(80, 48, 0); word(16'h7E, 8, 1); end join
      repeat (3) raw(1);                        // idle line
      for (i = 0; i < ns; i = i + 1) if (rec[i][0] !== st[i]) bad = bad + 1;
      check(ns > 128 + 24 + 3 + 4 && bad == 0, "frames sent");
      finish("hdlc_tx");
   end
endmodule
