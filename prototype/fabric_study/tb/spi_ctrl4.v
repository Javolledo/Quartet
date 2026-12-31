// The four modes, against a device that follows select and the clock edges.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, k, m, bad;  reg cpol = 0, cpha = 0;  reg q [0:1023], in [0:1023];
   wire sck = po[0] ^ cpol, cs_n = po[2];
   always @(negedge cs_n) if (run && !cpha) #8 pad[0] = q[0];
   always @(posedge sck) if (run && !cs_n) begin if (!cpha) begin in[n] = po[1]; n = n + 1; end else #8 pad[0] = q[n]; end
   always @(negedge sck) if (run && !cs_n) begin if (cpha) begin in[n] = po[1]; n = n + 1; end else #8 pad[0] = q[n]; end
   initial begin
      div = 6;  mid = 3;  msb = 1;  start;
      for (m = 0; m < 4; m = m + 1) begin
         tag = m;  repeat (5) @(posedge clk);  {cpha, cpol} = m;  nd = 0;  n = 0;  ng = 0;
         for (i = 0; i < 1024; i = i + 1) q[i] = $urandom;
         check(po[0] === cpol && po[2] === 1, "idle levels");
         put_random(80);  send(0, 80, m);  #100 sent;  repeat (12) @(posedge clk);
         bad = 0;  for (i = 0; i < 80; i = i + 1) begin if (in[i] !== d[i]) bad = bad + 1; d[i] = q[i]; end
         check(n == 80 && bad == 0, "bits sent");  check_got(0, 80, "bits received");
      end
      finish("spi_ctrl4");
   end
endmodule
