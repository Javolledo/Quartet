// SPI controller, mode 0, against a device that uses the clock edges.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer n = 0, i;  reg q [0:1023];  reg in [0:1023];
   always @(posedge po[0]) begin in[n] = po[1]; n = n + 1; end
   always @(negedge po[0]) #8 pad[0] = q[n];
   integer bad = 0;
   initial begin
      for (i = 0; i < 1024; i = i + 1) q[i] = $urandom;
      pad[0] = q[0];  div = 6;  mid = 3;  msb = 1;  start;
      put_random(160);  send(0, 160, 0);  #100 sent;  repeat (20) @(posedge clk);
      for (i = 0; i < 160; i = i + 1) begin if (in[i] !== d[i]) bad = bad + 1; d[i] = q[i]; end
      check(n == 160 && bad == 0, "bits sent");  check_got(0, 160, "bits received");
      finish("spi_ctrl");
   end
endmodule
