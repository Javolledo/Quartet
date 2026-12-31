// Three frames of a TDM bus of 4 Mbit/s for each of three slots.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer f, k, s, bad, nb;  reg b;
   initial begin
      div = 1;  mid = 0;  msb = 1;  start;
      for (s = 1; s < 8; s = s + 3) begin
         tag = s;  bad = 0;  nd = 0;  nb = 0;  rx_en = 0;  #100 ng = 0;  rx_en = 1;
         put_random(48);  send(0, 48, s);
         pad[2] = 1;  #120 pad[0] = 1;  #120 pad[0] = 0;  pad[2] = 0;
         for (f = 0; f < 3; f = f + 1) for (k = 0; k < 128; k = k + 1) begin
            b = $urandom;  pad[1] = b;  if (k == 127) pad[2] = 1;
            if (k / 16 == s) begin d[100 + nb] = b; end
            #120 pad[0] = 1;
            if (po[1] !== (k / 16 == s)) bad = bad + 1;
            if (k / 16 == s) begin if (po[0] !== d[nb]) bad = bad + 1; nb = nb + 1; end
            #120 pad[0] = 0;  pad[2] = 0;
         end
         #300 check(bad == 0, "slot sent");  check_got(100, 48, "slot received");  check(ng == 48, "nothing from other slots");
      end
      finish("tdm_slot");
   end
endmodule
