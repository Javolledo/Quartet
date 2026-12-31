// MLT-3 against the sequence 0, +, 0, -.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, st, bad = 0;  reg [1:0] lv;
   function [1:0] level(input integer s); level = (s % 4 == 1) ? 2'b01 : (s % 4 == 3) ? 2'b10 : 2'b00; endfunction
   initial begin
      div = 8;  mid = 4;  sync_en = 1;  sync_pat = 8'hD5;  start;
      put_random(160);  fork record(160, 8, 8 + 3); send(0, 160, 0); join
      st = 0;  for (i = 0; i < 160; i = i + 1) begin st = st + d[i]; if (rec[i][1:0] !== level(st)) bad = bad + 1; end
      check(bad == 0, "line code");
      rx_en = 0;  div = 48;  mid = 24;  #100 rx_en = 1;  nd = 0;  for (i = 0; i < 15; i = i + 1) put(~i[0]);  put(1);  put_random(160);  st = 0;
      for (i = 0; i < nd; i = i + 1) begin st = st + d[i]; pad[1:0] = level(st); #(780 + $urandom_range(0, 40)); end
      #2000 check_got(16, 160, "bits received");
      finish("mlt3");
   end
endmodule
