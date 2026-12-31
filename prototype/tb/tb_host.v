// A host write that finds no free memory slot, followed by another command: the waiting write must keep its address and data.
`timescale 1ns/1ps
module tb;
   reg clk = 0, rst_n = 0, sck = 0, cs_n = 1, mosi = 0, gnt = 0;  wire miso, req, we, err;  wire [11:0] addr;  wire [15:0] wdata;
   integer i, bad = 0;
   always #8.333 clk = ~clk;
   host u_host (clk, rst_n, sck, cs_n, mosi, miso, req, we, addr, wdata, gnt, 16'h0, err);
   task word(input [15:0] w); for (i = 15; i >= 0; i = i - 1) begin mosi = w[i]; #100 sck = 1; #100 sck = 0; end endtask
   task slot; begin @(negedge clk) gnt = req; @(negedge clk) gnt = 0; end endtask
   initial begin
      #100 rst_n = 1;  #100 cs_n = 0;  word(16'h8010);  word(16'h1234);  #200 cs_n = 1;
      #200 cs_n = 0;  word(16'h8540);  #200;
      if (!req || !we || addr !== 12'h010 || wdata !== 16'h1234 || err) bad = bad + 1;   // still the first write
      word(16'h5678);  #200;
      if (addr !== 12'h010 || wdata !== 16'h1234 || !err) bad = bad + 1;                 // the second one is dropped and reported
      slot;  #100;  if (req) bad = bad + 1;
      word(16'h9ABC);  #200;
      if (!req || addr !== 12'h541 || wdata !== 16'h9ABC) bad = bad + 1;                 // and the next one goes to its own address
      $display("host: a waiting write and three later words, %0d checks wrong", bad);
      if (bad != 0) $fatal(1, "FAIL host");
      $display("PASS host"); $finish;
   end
endmodule
