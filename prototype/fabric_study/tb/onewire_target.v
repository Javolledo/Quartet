// 1-Wire controller with the slots of the standard, ten times faster: reset, 32 bits written, 32 bits read.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   reg host = 1;  wire bus = po[0] & host;  always @(bus) pad[0] <= #5 bus;
   integer i, bad = 0;
   initial begin
      pad = 1;  txsync = 1;  div = 360;  mid = 180;  idle = 1;  start;  #2000;
      host = 0;  #52000 host = 1;  #7000 check(ne0 == 1, "reset");
      ng = 0;  rx_en = 0;  #50 rx_en = 1;  put_random(32);
      for (i = 0; i < 32; i = i + 1) begin host = 0; #(d[i] ? 600 : 6000) host = 1; #(d[i] ? 6400 : 1000); end
      check_got(0, 32, "bits written");  check(ne0 == 1, "a slot is not a reset");
      send(0, 32, 0);  #6300;                   // with TXSYNC a word waits for rx_end
      for (i = 0; i < 32; i = i + 1) begin host = 0; #300 host = 1; #1100 if (bus !== d[i]) bad = bad + 1; #5600; end
      check(bad == 0, "bits read");
      finish("onewire_target");
   end
endmodule
