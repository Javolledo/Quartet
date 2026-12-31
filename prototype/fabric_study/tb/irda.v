// IrDA SIR: pulses of 3/16 for the zeros, one per bit. The receiver gets active-low pulses of 1.6 us scaled, shorter than 3/16.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, j, bad = 0;
   initial begin
      pad = 1;  div = 4;  mid = 2;  rx_nb = 9;  start;
      put_random(80);
      fork record(80*16, 4, 3); send(0, 80, 0); join
      for (i = 0; i < 80; i = i + 1) begin
         j = 0;  for (integer q = 0; q < 16; q = q + 1) j = j + rec[16*i + q][0];
         if (j != (d[i] ? 0 : 3)) bad = bad + 1;
      end
      check(bad == 0, "pulses sent");
      sent;  div = 64;  mid = 48;  nd = 0;  put(0);  put_random(9);  for (i = 0; i < 6; i = i + 1) begin put(0); put_random(9); end
      wait (u_lu.rc == 10);  rx_en = 0;  #60 rx_en = 1;  ng = 0;
      for (i = 0; i < 70; i = i + 1) begin
         if (!d[i]) begin pad[0] = 0; #(100 + $urandom_range(0, 100)) pad[0] = 1; end else #150;
         wait (u_lu.rc > 30);  wait (u_lu.rc < 4);
      end
      #500 check_got(0, 70, "bits received");
      finish("irda");
   end
endmodule
