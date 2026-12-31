// 1-Wire device that measures the slots with the limits of the standard speed, ten times faster to save simulation time.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, nw = 0, bad = 0;  real t0, lo;  reg dev = 1;  reg q [0:255];  reg reading = 0;
   wire bus = po[0] & dev;
   always @(bus) pad[0] <= #5 bus;
   always @(negedge po[0]) if (run) begin       // the device answers in the slot that it sees start
      if (n > 0 && $realtime - t0 < 6100) bad = bad + 1;
      t0 = $realtime;
      if (reading) begin if (!q[n]) begin dev = 0; #3000 dev = 1; end n = n + 1; end
   end
   always @(posedge po[0]) if (run && t0 > 0) begin
      lo = $realtime - t0;
      if (!reading) begin if (d[n] ? (lo < 100 || lo > 1500) : (lo < 6000 || lo > 12000)) bad = bad + 1; n = n + 1; end
      else if (lo > 1500) bad = bad + 1;
   end
   initial begin
      pad = 1;  div = 39;  mid = 19;  t0 = 0;  idle = 1;  start;
      put_random(48);  send(0, 48, 0);  #100 sent;  #1000 check(n == 48 && bad == 0, "slots written");
      reading = 1;  n = 0;  ng = 0;  nd = 0;  rx_en = 0;  #100 rx_en = 1;
      put_random(48);  for (i = 0; i < 48; i = i + 1) q[i] = d[i];
      word(16'hffff, 16, 0);  word(16'hffff, 16, 0);  word(16'hffff, 16, 0);  #100 sent;  #100;
      check(n == 48 && bad == 0, "read slots");  check_got(0, 48, "bits read");
      finish("onewire");
   end
endmodule
