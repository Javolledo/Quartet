// I2C controller against a target that stretches the clock, with the fast-mode times of the standard.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   reg sdt = 1, sct = 1;  wire scl = po[0] & sct, sda = po[1] & sdt;
   always @* pad[1:0] = {sda, scl};
   integer i, n = 0, starts = 0, stops = 0, bad = 0, slow = 0;  reg in [0:255], q [0:255];  real tr = 0, tf = 0, tc = 0;
   always @(negedge sda) if (run && scl) begin starts = starts + 1; if ($realtime - tr < 600) slow = slow + 1; tc = $realtime; n = 0; end
   always @(posedge sda) if (run && scl) begin stops = stops + 1; if ($realtime - tr < 600) slow = slow + 1; end
   always @(posedge scl) if (run) begin tr = $realtime; if ($realtime - tf < 1300) slow = slow + 1; in[n] = sda; n = n + 1; end
   always @(negedge scl) if (run) begin
      if ($realtime - tr < 600 || $realtime - tc < 600) slow = slow + 1;
      tf = $realtime;
      if (n == 7) begin sct = 0; #5000 sct = 1; end                     // stretches before the ninth... seventh bit
   end
   always @(negedge scl) if (run) #300 sdt = (n == 8 || (n > 8 && n < 17)) ? q[n] : 1'b1;
   initial begin
      pad = 3;  div = 41;  mid = 20;  msb = 1;  rx_nb = 8;  for (i = 0; i < 256; i = i + 1) q[i] = $urandom;  q[8] = 0;  idle = 3;  start;
      #3000 put_random(8);  put(1);
      word(16'h0001, 1, 1);  send(0, 9, 0);  word(16'h01fe, 9, 0);  word(16'h0000, 1, 1);
      #100 sent;  #1000;
      for (i = 0; i < 8; i = i + 1) if (in[i] !== d[i]) bad = bad + 1;
      check(bad == 0, "byte sent");  check(starts == 1 && stops == 1, "one start, one stop");  check(slow == 0, "times of the standard");
      check(sda && scl, "bus free");
      nd = 0;  put(0);                          // the received stream also holds the bit of the start
      // got: start(1 bit), 9 bits, 9 bits. The word size is 9, so bit 1 is the first one of the address
      bad = 0;  for (i = 0; i < 17; i = i + 1) if (got[i+1] !== in[i]) bad = bad + 1;
      check(ng >= 18 && bad == 0, "bits read back");  check(ne0 >= 1, "acknowledge event");
      for (i = 9; i < 17; i = i + 1) if (in[i] !== q[i]) bad = bad + 1;
      check(bad == 0, "byte read");
      finish("i2c_ctrl");
   end
endmodule
