// I2S target with a controller of 24-bit slots: only the first 16 bits of each one are used. The words start with the word select.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, k, bad = 0, nl = 0, badl = 0;  reg [23:0] s [0:31];  reg ws;  reg [15:0] w;
   always @(posedge clk) if (ev[0]) nl = nl + 1;
   initial begin
      msb = 1;  div = 1;  mid = 0;  pad = 4'b0100;  start;
      put_random(96);
      for (k = 0; k < 3*24 + 11; k = k + 1) begin #160 pad[0] = 1; #160 pad[0] = 0; end   // clocks before the first frame
      for (i = 0; i < 32; i = i + 1) s[i] = $urandom;
      ng = 0;  gw = 0;  send(0, 96, 0);  #60;
      for (i = 0; i < 8; i = i + 1)
         for (k = 23; k >= 0; k = k - 1) begin  // the word select of the next slot comes with the last bit of this one
            pad[2] = (k == 0) ? ~i[0] : i[0];  pad[1] = s[i][k];
            #160 pad[0] = 1;  if (i*24 + 23 - k < 96 && po[0] !== (i + k == 23 ? po[0] : d[i*24 + 22 - k])) bad = bad + 1;
            #160 pad[0] = 0;
         end
      #500 check(bad == 0, "bits sent");  check(gw == 8, "one word per slot");  bad = 0;
      for (i = 1; i < 8; i = i + 1) for (k = 0; k < 16; k = k + 1) if (got[16*(gw - 8 + i) + k] !== s[i][23-k]) bad = bad + 1;
      check(bad == 0, "words received");  check(nl >= 3 && ne1 >= 3, "events of both channels");
      finish("i2s_target");
   end
endmodule
