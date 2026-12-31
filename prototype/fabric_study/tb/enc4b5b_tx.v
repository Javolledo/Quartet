// The 16 codes, in random order, decoded with the inverse table.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0;  reg [4:0] c;  reg [3:0] v;
   reg [79:0] table_ = {5'h1D, 5'h1C, 5'h1B, 5'h1A, 5'h17, 5'h16, 5'h13, 5'h12, 5'h0F, 5'h0E, 5'h0B, 5'h0A, 5'h15, 5'h14, 5'h09, 5'h1E};
   initial begin
      div = 6;  mid = 3;  msb = 1;  start;
      for (i = 0; i < 16; i = i + 1) begin v = 5*i + 3; put(v[3]); put(v[2]); put(v[1]); put(v[0]); end
      put_random(64);  repeat (16) put(0);
      fork record(170, 6, 3); send(0, 144, 0); join
      for (i = 0; i < 32; i = i + 1) begin      // the code leaves one bit after its last data bit: positions 4, 9, 14
         for (k = 0; k < 5; k = k + 1) c[4-k] = rec[4 + 5*i + k][0];
         v = {d[4*i], d[4*i+1], d[4*i+2], d[4*i+3]};
         if (c !== table_[5*v +: 5]) bad = bad + 1;
      end
      check(bad == 0, "codes");
      finish("enc4b5b_tx");
   end
endmodule
