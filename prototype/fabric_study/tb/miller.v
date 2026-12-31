// Miller code against its two rules: a one has an edge in the middle, two zeros have an edge between them, and there are no others.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, bad = 0;  reg p0 = 0, lv = 0;
   initial begin
      div = 16;  mid = 8;  sync_en = 1;  sync_pat = 8'hD5;  start;
      check(l[0] == 0, "quiet line");
      put(1); put_random(159);
      fork record(320, 8, 5); send(0, 160, 0); join
      for (i = 1; i < 320; i = i + 1) if ((rec[i][0] ^ rec[i-1][0]) !== (i[0] ? d[i/2] : ~d[i/2] & ~d[i/2 - 1])) bad = bad + 1;
      check(bad == 0, "line code");
      rx_en = 0;  div = 32;  mid = 16;  #100 rx_en = 1;  nd = 0;  put(1);  for (i = 0; i < 25; i = i + 1) put(~i[0]);  put(1);  put_random(192);
      for (i = 0; i < nd; i = i + 1) begin
         if (i > 0 && !d[i] && !d[i-1]) lv = ~lv;
         pad[0] = lv;  #(530 + $urandom_range(0, 20));  if (d[i]) lv = ~lv;  pad[0] = lv;  #(530 + $urandom_range(0, 20));
      end
      #2000 check_got(nd - 192, 176, "bits received");  check(ne0 >= 1, "phase event");
      finish("miller");
   end
endmodule
