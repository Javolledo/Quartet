// I2C target against a controller at 400 kHz: starts, stops and bits in both directions.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, bad = 0, k;
   initial begin
      pad = 4'b0011;  div = 1;  mid = 0;  msb = 1;  rx_nb = 8;  start;
      put_random(144);  ne0 = 0;  ne1 = 0;
      for (k = 0; k < 8; k = k + 1) begin
         #600 pad[1] = 0;  #600 pad[0] = 0;     // start
         rx_en = 0;  #100 rx_en = 1;
         send(18*k + 9, 9, 0);
         for (i = 0; i < 9; i = i + 1) begin
            #600 pad[1] = d[18*k + i];  #600 pad[0] = 1;  if (po[0] !== d[18*k + 9 + i]) bad = bad + 1;  #600 pad[0] = 0;
         end
         #100 pad[1] = 0;  #600 pad[0] = 1;  #600 pad[1] = 1;   // stop
      end
      #600 for (i = 0; i < 72; i = i + 1) d[i] = d[18*(i/9) + i%9];
      check(ne0 == 8 && ne1 == 8, "starts and stops");  check(bad == 0, "bits sent");  check_got(0, 72, "bits received");
      finish("i2c_target");
   end
endmodule
