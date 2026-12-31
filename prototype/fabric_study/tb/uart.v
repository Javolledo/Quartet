// UART 8N1 at 3 Mbit/s, both directions at once, 3 % of clock error, frames without a pause, and a bad stop bit.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   localparam real B = 333.32;
   integer i, j, k, bad = 0;  reg [7:0] tb_d [0:31], w;  real e;
   task frame(input [7:0] b, input stop); begin pad[0] = 0; #(e*B); for (j = 0; j < 8; j = j + 1) begin pad[0] = b[j]; put(b[j]); #(e*B); end pad[0] = stop; #(e*B); end endtask
   initial begin
      pad = 1;  div = 20;  mid = 8;  rx_nb = 7;  idle = 1;  start;
      for (i = 0; i < 32; i = i + 1) begin tb_d[i] = $urandom; word({6'b1, 1'b1, tb_d[i], 1'b0}, 10, 0); end
      fork
         for (i = 0; i < 32; i = i + 1) begin   // reference receiver
            @(negedge po[0]);  #(1.5*B);
            for (k = 0; k < 8; k = k + 1) begin w[k] = po[0]; #(B); end
            if (w !== tb_d[i] || po[0] !== 1) bad = bad + 1;
         end
         begin #1000 e = 1.03; repeat (16) frame($urandom, 1); #777 e = 0.97; repeat (16) frame($urandom, 1); #500; end
      join
      check(bad == 0, "bytes sent");  check_got(0, 256, "bytes received");  check(ng == 256 && ne0 == 0, "no framing error");
      frame(8'h00, 0);  pad[0] = 1;  #3000 check(ne0 == 1, "framing error");
      finish("uart");
   end
endmodule
