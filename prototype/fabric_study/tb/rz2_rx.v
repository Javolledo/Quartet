// Words of 32 bits with gaps of four bits, spikes shorter than half a pulse, a clock 2 % off and one wrong parity.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, r;  reg [31:0] w;  real h;
   task bits(input b); begin pad[1:0] = b ? 2'b01 : 2'b10; #(h) pad[1:0] = 0; #(h); end endtask
   initial begin
      div = 60;  mid = 15;  start;  #6000;  ne0 = 0;  ne1 = 0;
      for (r = 0; r < 6; r = r + 1) begin
         h = r[0] ? 510.0 : 490.0;
         w = $urandom;  w[31] = ~^w[30:0] ^ (r == 5);
         for (k = 0; k < 32; k = k + 1) begin put(w[k]); bits(w[k]); end
         #1000 pad[r[0]] = 1;  #100 pad = 0;  #5000;
         check(ne0 == r + 1 && gw == 2*(r + 1), "one gap and two words of 16");  check(ne1 == (r == 5), "parity");
      end
      check_got(0, 192, "bits received");
      finish("rz2_rx");
   end
endmodule
