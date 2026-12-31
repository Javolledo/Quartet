// SPI target, mode 0, against a controller with its own clock at 4 MHz. Traffic for another target must not move it.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, bad = 0;
   initial begin
      pad = 4'b0100;  div = 1;  mid = 0;  msb = 1;  start;
      put_random(160);  send(0, 160, 0);  #300;
      for (i = 0; i < 160; i = i + 1) put($urandom);
      repeat (9) begin #125 pad[0] = 1; #125 pad[0] = 0; end
      #50 pad[2] = 0;  #200;
      for (i = 0; i < 160; i = i + 1) begin
         pad[1] = d[160+i];  #125 pad[0] = 1;  if (po[0] !== d[i]) bad = bad + 1;  #125 pad[0] = 0;
      end
      #300 check(bad == 0, "bits sent");  check_got(160, 160, "bits received");
      finish("spi_target");
   end
endmodule
