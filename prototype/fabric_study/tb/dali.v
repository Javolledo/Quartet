// DALI, forty times faster than real: 1 = low then high on the bus. Start bit, data, two stop bits. Then a collision.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   localparam real H = 1066.6;                  // half bit, 64 clocks
   reg node = 1;  wire bus = po[0] & node;  always @(bus) pad[0] <= #30 bus;
   integer i, k, bad = 0;
   initial begin
      pad = 1;  div = 128;  mid = 64;  msb = 1;  rx_nb = 8;  idle = 1;  start;
      put(1); put_random(16);                   // the start bit is a one
      #5000 fork record(38, 64, 33); send(0, 17, 0); join
      for (i = 0; i < 34; i = i + 1) if (rec[i][0] !== (i[0] ? d[i/2] : ~d[i/2])) bad = bad + 1;
      for (i = 34; i < 38; i = i + 1) if (rec[i][0] !== 1) bad = bad + 1;
      check(bad == 0, "frame sent");  check(ne0 == 0, "no collision");
      div = 160;  mid = 96;  #5000 check(ne1 >= 1, "end of frame");
      for (k = 0; k < 4; k = k + 1) begin
         rx_en = 0;  #200 ng = 0;  rx_en = 1;  nd = 0;  put(1);  put_random(8);
         for (i = 0; i < 9; i = i + 1) begin node = ~d[i]; #(H*(k[0] ? 1.02 : 0.98)) node = d[i]; #(H*(k[0] ? 1.02 : 0.98)); end
         node = 1;  #8000 check_got(0, 9, "answer received");
      end
      ne0 = 0;  div = 128;  mid = 64;  word(16'hffff, 9, 0);  #(H*6) node = 0;  #(H*4) node = 1;  sent;  check(ne0 >= 1, "collision");
      finish("dali");
   end
endmodule
