// Full duplex: the transmitter sends while the receiver takes other frames.
`timescale 1ns/1ps
module tb;
`include "common.vh"
`include "hdlc_ref.vh"
`include "hdlc_rx.vh"
   integer j, k, z, bad = 0;  reg e [0:255];  reg [15:0] w;
   initial begin
      sync_en = 1;  sync_pat = 8'h7E;  div = 60;  mid = 30;  start;
      fork
         receive;
         record(200, 60, 31);
         begin
            word(16'h7E, 8, 1);
            for (j = 0; j < 8; j = j + 1) begin w = (j == 3) ? 16'hffff : $urandom; for (k = 0; k < 16; k = k + 1) e[16*j + k] = w[k]; word(w, 16, 0); end
            word(16'h7E, 8, 1);
         end
      join
      z = 0;  k = 8;                            // reference receiver: drops the bit after five ones
      for (j = 0; j < 128; j = j + 1) begin
         if (rec[k][0] !== e[j]) bad = bad + 1;
         z = rec[k][0] ? z + 1 : 0;  k = k + 1;
         if (z == 5) begin if (rec[k][0] !== 0) bad = bad + 1; k = k + 1; z = 0; end
      end
      check(bad == 0 && k > 8 + 128 + 2, "frame sent");
      w = 0;  for (j = 0; j < 8; j = j + 1) w[j] = rec[k + j][0];
      check(w == 16'h7E, "closing flag");
      finish("hdlc");
   end
endmodule
