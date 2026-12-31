// SWD: a read of a target that drives after the rising edge. Request, turnaround, acknowledge and data, turnaround.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, n = 0, bad = 0, fight = 0;  reg td = 0, toe = 0;  reg in [0:127];  reg [35:0] q;
   wire dio = po[2] ? po[1] : toe ? td : 1'b1;  always @* pad[0] = dio;
   always @(posedge po[0]) begin                // 8 bits of request, one turnaround, 36 bits of the target, one turnaround
      in[n] = dio;  n = n + 1;
      if (n >= 9 && n < 45) begin #8 toe = 1; td = q[n - 9]; end else #8 toe = 0;
   end
   always @(posedge clk) if (toe && po[2]) fight = fight + 1;
   initial begin
      q = {$urandom, $urandom};  div = 8;  mid = 4;  rx_nb = 0;  start;
      put(1); put(0); put(1); put(1); put(0); put(0); put(0); put(1);
      send(0, 8, 1);  word(0, 1, 0);  word(0, 16, 0);  word(0, 16, 0);  word(0, 4, 0);  word(0, 1, 0);  word(16'hA5, 8, 1);
      #100 sent;  #200;
      for (i = 0; i < 8; i = i + 1) if (in[i] !== d[i] || in[46+i] !== (8'hA5 >> i & 1'b1)) bad = bad + 1;
      check(n == 54 && bad == 0, "request and data sent");  check(fight == 0, "never two drivers");
      bad = 0;  for (i = 0; i < 36; i = i + 1) if (got[1 + i] !== q[i]) bad = bad + 1;
      check(ng == 38 && bad == 0, "answer of the target");
      finish("swd");
   end
endmodule
