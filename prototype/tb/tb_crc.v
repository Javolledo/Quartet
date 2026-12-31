// CRC of "123456789" with the parameters of Ethernet, USB data and USB tokens against the published check values.
`timescale 1ns/1ps
module tb;
   reg clk = 0, rst_n = 0, we = 0, a = 0, init = 0, v = 0, b = 0;  reg [31:0] d;  wire [31:0] c, r;
   always #5 clk = ~clk;
   crc u_crc (clk, rst_n, we, a, d, init, v, b, c, r);
   integer i, j;  reg [71:0] text = "987654321"; // byte 0 is '1'
   task check(input [31:0] poly, seed, mask, want);
      begin
         @(negedge clk); we = 1; a = 0; d = poly;
         @(negedge clk); a = 1; d = seed;
         @(negedge clk); we = 0; init = 1;
         @(negedge clk); init = 0;
         for (i = 0; i < 9; i = i + 1) for (j = 0; j < 8; j = j + 1) begin v = 1; b = text[8*i+j]; @(negedge clk); end
         v = 0;
         $display("crc: got %h, want %h", r & mask, want);
         if ((r & mask) !== want) $fatal(1, "FAIL crc");
      end
   endtask
   initial begin
      #12 rst_n = 1;
      check(32'h04C11DB7, 32'hFFFFFFFF, 32'hFFFFFFFF, 32'hCBF43926);
      check(32'h80050000, 32'hFFFF0000, 32'h0000FFFF, 32'h0000B4C8);
      check(32'h28000000, 32'hF8000000, 32'h0000001F, 32'h00000019);
      $display("PASS crc"); $finish;
   end
endmodule
