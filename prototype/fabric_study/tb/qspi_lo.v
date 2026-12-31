// The clock and half of the data of a quad SPI. The device takes the lines at every rising edge.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, bad = 0;  reg [1:0] in [0:255];
   always @(po[1:0]) if (po[2] && n > 0) bad = bad + 1;       // the data only changes while the clock is low
   always @(posedge po[2]) begin in[n] = po[1:0]; n = n + 1; end
   initial begin
      div = 6;  mid = 3;  msb = 1;  start;
      put_random(160);  put(0);  put(0);  send(0, 162, 0);  #100 sent;  #100;
      for (i = 0; i < 80; i = i + 1) if (in[i+1] !== {d[2*i], d[2*i+1]}) bad = bad + 1;   // the first edge comes before the first data
      check(n == 81 && bad == 0, "bits sent");
      finish("qspi_lo");
   end
endmodule
