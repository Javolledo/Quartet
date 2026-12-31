// I3C private write: start, address with acknowledge in open drain, three bytes with their T bit in push-pull, stop.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   reg sdt = 1;  wire scl = po[0], sda = po[1] & sdt;  always @* pad[1:0] = {sda, scl};
   integer i, k, n = 0, starts = 0, stops = 0, bad = 0;  reg in [0:255], pp [0:255];  reg [7:0] b [0:3];
   always @(negedge sda) if (own[1] && scl) begin starts = starts + 1; n = 0; end
   always @(posedge sda) if (own[1] && scl) stops = stops + 1;
   always @(posedge scl) if (own[1]) begin in[n] = sda; pp[n] = po[2]; n = n + 1; end
   always @(negedge scl) #20 sdt = (n != 8);    // acknowledge
   initial begin
      pad = 3;  idle = 3;  div = 12;  mid = 6;  msb = 1;  rx_nb = 8;  start;  for (i = 0; i < 4; i = i + 1) b[i] = $urandom;
      #500 word(1, 1, 1);  word({b[0], 1'b1}, 9, 2);
      for (i = 1; i < 4; i = i + 1) begin word(b[i], 8, 0); word(0, 1, 4); end
      word(0, 1, 0);  word(0, 1, 1);  #100 sent;  #300;
      check(starts == 1 && stops == 1, "one start, one stop");  check(ne0 == 1, "acknowledge");
      for (k = 0; k < 8; k = k + 1) if (in[k] !== b[0][7-k] || pp[k] !== 0) bad = bad + 1;
      for (i = 1; i < 4; i = i + 1) begin
         for (k = 0; k < 8; k = k + 1) if (in[9*i + k] !== b[i][7-k] || pp[9*i + k] !== 1) bad = bad + 1;
         if (in[9*i + 8] !== ~^b[i]) bad = bad + 1;
      end
      check(bad == 0, "bits and parity");  check(sda && scl, "bus free");
      finish("i3c_ctrl");
   end
endmodule
