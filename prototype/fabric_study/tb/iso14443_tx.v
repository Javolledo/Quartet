// Position of every pause, bit by bit.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0;  reg [3:0] want;
   initial begin
      div = 8;  mid = 4;  start;
      put_random(120);  fork record(480, 8, 4); send(0, 120, 0); join
      for (i = 0; i < 120; i = i + 1) begin
         want = d[i] ? 4'b1011 : (i > 0 && d[i-1]) ? 4'b1111 : 4'b1110;
         for (k = 0; k < 4; k = k + 1) if (rec[4*i + k][0] !== want[k]) bad = bad + 1;
      end
      check(bad == 0, "pauses");  sent;  #200 check(l[0] === 1, "field on when idle");
      finish("iso14443_tx");
   end
endmodule
