// The clock comes from the other unit: 12 clocks of the chip, 5 MHz. The data must be ready half a period before the rising edge, minus the
// five clocks of the path: one of the late line, one of the block, two of shifting, one of the pin.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, bad = 0;
   initial begin
      div = 1;  mid = 0;  msb = 1;  start;
      put_random(160);  send(0, 160, 0);  #300;
      for (i = 0; i < 80; i = i + 1) begin
         pad[0] = 1;  #(6*T) pad[0] = 0;  #(6*T);
         if (po[1:0] !== {d[2*i], d[2*i+1]}) bad = bad + 1;
      end
      check(bad == 0, "bits sent");
      finish("qspi_hi");
   end
endmodule
