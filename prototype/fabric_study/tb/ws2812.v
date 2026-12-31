// WS2812 at 800 kbit/s against the limits of its data sheet: 0 = 0.4 us high, 1 = 0.8 us high, 150 ns of tolerance.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, bad = 0;  real up = 0, h, p;
   always @(posedge po[0]) begin if (n > 0) begin p = $realtime - up; if (p < 1150 || p > 1350) bad = bad + 1; end up = $realtime; end
   always @(negedge po[0]) if (up > 0) begin h = $realtime - up; if (h < (d[n] ? 650 : 250) || h > (d[n] ? 950 : 550)) bad = bad + 1; n = n + 1; end
   initial begin
      div = 25;  mid = 12;  msb = 1;  start;
      put_random(144);  send(0, 144, 0);  #100 sent;  #100 check(n == 144 && bad == 0, "pulses sent");
      div = 1023;  mid = 36;  nd = 0;  put_random(160);
      for (i = 0; i < 160; i = i + 1) begin
         h = (d[i] ? 800 : 400) - 100 + $urandom_range(0, 200);
         pad[0] = 1;  #(h) pad[0] = 0;  #(1250 - h);
      end
      #1000 check_got(0, 160, "bits received");
      finish("ws2812");
   end
endmodule
