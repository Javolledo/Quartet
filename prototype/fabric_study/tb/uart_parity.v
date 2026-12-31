// 8E1 at 3 Mbit/s: good frames, a wrong parity bit and a wrong stop bit.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   localparam real B = 333.32;
   integer i, j;  reg [7:0] w;
   task frame(input [7:0] b, input flip, input stop);
      begin pad[0] = 0; #(1.02*B); for (j = 0; j < 8; j = j + 1) begin pad[0] = b[j]; put(b[j]); #(1.02*B); end pad[0] = ^b ^ flip; #(1.02*B); pad[0] = stop; #(1.02*B); end
   endtask
   initial begin
      pad = 1;  div = 20;  mid = 8;  rx_nb = 7;  idle = 1;  start;  #1000;
      repeat (24) frame($urandom, 0, 1);
      #500 check_got(0, 192, "bytes received");  check(ne0 == 0 && ne1 == 0, "no error");
      frame(8'h5B, 1, 1);  #500 check(ne0 == 0 && ne1 == 1, "parity error");
      frame(8'h5B, 0, 0);  pad[0] = 1;  #4000 check(ne0 == 1, "framing error");
      word({5'b11111, 1'b1, 1'b1, 8'h5B, 1'b0}, 11, 0);  @(negedge po[0]);  #(1.5*B);
      for (i = 0; i < 8; i = i + 1) begin w[i] = po[0]; #(B); end
      check(w == 8'h5B && po[0] == 1, "byte sent");
      finish("uart_parity");
   end
endmodule
