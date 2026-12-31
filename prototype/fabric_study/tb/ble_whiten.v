// Bluetooth LE whitening against a reference written as in the standard: position 0 is a one, positions 1 to 6 hold the channel (0 here).
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, bad = 0;  reg [6:0] r;  reg w [0:255];
   initial begin                                // r[k]: position k. Out at position 6, back into 0 and into 4
      r = 7'b0000001;
      for (i = 0; i < 256; i = i + 1) begin w[i] = r[6]; r = {r[5], r[4], r[3] ^ r[6], r[2], r[1], r[0], r[6]}; end
   end
   initial begin
      div = 8;  mid = 4;  tag = 2;  start;
      put_random(160);  #200 tag = 0;  repeat (4) @(posedge clk);
      fork record(160, 8, 4); send(0, 160, 0); join
      for (i = 0; i < 160; i = i + 1) if (rec[i][0] !== (d[i] ^ w[i])) bad = bad + 1;
      check(bad == 0, "bits sent");
      tag = 3;  div = 60;  mid = 30;  #1500 rx_en = 0;  #100 rx_en = 1;  ng = 0;  nd = 0;  put_random(160);
      repeat (8) begin pad[0] = ~pad[0]; #1000; end
      tag = 1;                                 // the thread releases the register just before the first bit
      for (i = 0; i < 160; i = i + 1) begin pad[0] = d[i] ^ w[i]; #1000; end
      #500 check_got(0, 160, "bits received");
      finish("ble_whiten");
   end
endmodule
