// SENT frames with a tick of 3 us, twenty times faster: calibration pulse, status, six nibbles and checksum. The clock of the sensor is 2 % off.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   localparam real TICK = 153.0;                // 9.18 clocks for a timer of 9
   integer i, k;  reg [3:0] nib;
   task pulse(input integer ticks); begin pad[0] = 0; #(5*TICK) pad[0] = 1; #((ticks - 5)*TICK); end endtask
   initial begin
      pad = 1;  div = 9;  mid = 4;  msb = 1;  rx_nb = 3;  start;  #2000;
      pulse(20);  ng = 0;  ne0 = 0;             // the first edge has nothing before it
      rx_en = 0;  #50 rx_en = 1;
      for (k = 0; k < 4; k = k + 1) begin
         pulse(56);
         for (i = 0; i < 8; i = i + 1) begin nib = 8*k + i; pulse(12 + nib); put(nib[3]); put(nib[2]); put(nib[1]); put(nib[0]); end
      end
      pad[0] = 0;  #500;
      check(ne0 == 4, "calibration pulses");
      for (i = 0; i < 128; i = i + 1) got[i] = got[i + (ng > 128 ? ng - 128 : 0)];
      check_got(0, 128, "nibbles");
      finish("sent_rx");
   end
endmodule
