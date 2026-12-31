// USB low speed: both lines, end of packet and direction when sending. Then a packet from another device, with its SE0.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n, k, bad;  reg lv;  reg [2:0] ref_l [0:2047];
   task level(input b); begin if (!b) lv = ~lv; pad[1:0] = {lv, ~lv}; #(655 + $urandom_range(0, 20)); end endtask
   initial begin
      pad = 2;  div = 40;  mid = 20;  sync_en = 1;  sync_pat = 8'h80;  start;
      repeat (7) put(0);  put(1);  put_random(60);  repeat (20) put(1);  put_random(40);
      n = 0;  k = 0;  lv = 1;                   // lv = 1: J, D- high
      for (i = 0; i < nd; i = i + 1) begin
         if (!d[i]) lv = ~lv;
         ref_l[n] = {1'b1, lv, ~lv};  n = n + 1;  k = d[i] ? k + 1 : 0;
         if (k == 6) begin lv = ~lv; ref_l[n] = {1'b1, lv, ~lv}; n = n + 1; k = 0; end
      end
      repeat (2) begin ref_l[n] = 3'b100; n = n + 1; end
      ref_l[n] = 3'b110;  n = n + 1;
      fork record(n, 40, 20); begin send(0, nd, 0); word(0, 2, 1); word(16'hffff, 1, 0); end join
      bad = 0;  for (i = 0; i < n; i = i + 1) if (rec[i] !== ref_l[i]) bad = bad + 1;
      check(bad == 0, "packet sent");
      sent;  repeat (80) @(posedge clk);
      check(l[2] == 0 && ng == 0, "bus released, nothing received");
      rx_en = 0;  #200 rx_en = 1;  ne0 = 0;  lv = 1;  k = 0;  nd = 0;  repeat (7) put(0);  put(1);  repeat (12) put(1);  put_random(180);
      for (i = 0; i < nd; i = i + 1) begin
         level(d[i]);  k = d[i] ? k + 1 : 0;
         if (k == 6) begin level(0); k = 0; end
      end
      pad = 0;  #1330 pad = 2;  #1000;
      check_got(8, 192, "packet received");  check(ne0 == 1, "one end of packet");
      finish("usb");
   end
endmodule
