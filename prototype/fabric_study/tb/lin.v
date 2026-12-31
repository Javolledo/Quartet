// A slave that hears a break, the sync byte and data, answers, and then finds a collision. The clock of the bus is 1.5 % off.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   localparam real B = 338.3;
   reg node = 1;  wire bus = po[0] & node;  always @(bus) pad[0] <= #40 bus;
   integer i, j;  reg [7:0] w;
   task frame(input [7:0] b); begin node = 0; #(B); for (j = 0; j < 8; j = j + 1) begin node = b[j]; put(b[j]); #(B); end node = 1; #(1.5*B); end endtask
   initial begin
      pad = 1;  idle = 1;  div = 20;  mid = 9;  rx_nb = 7;  start;  #2000;
      node = 0;  #(13*B) node = 1;  #(2*B);  check(ne0 == 1, "break");
      rx_en = 0;  #60 rx_en = 1;  ng = 0;  nd = 0;  frame(8'h55);  frame(8'h00);  frame(8'hff);  repeat (6) frame($urandom);
      check_got(0, 72, "bytes received");  check(ne0 == 1, "a zero byte is not a break");  check(ne1 == 0, "no collision");
      word({6'b111111, 1'b1, 8'h3A, 1'b0}, 11, 0);  @(negedge po[0]);  #(1.5*T*20);
      for (i = 0; i < 8; i = i + 1) begin w[i] = po[0]; #(20*T); end
      sent;  check(w == 8'h3A, "byte sent");  check(ne1 == 0, "no collision with itself");
      word(16'hffff, 12, 0);  #1500 node = 0;  #1000 node = 1;  sent;  #100 check(ne1 >= 1, "collision");
      finish("lin");
   end
endmodule
