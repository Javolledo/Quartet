// The eFPGA as the bit layer of an I2C target at 400 kHz: 200 transfers of two bytes. SETUP is the time in ns between the
// last change of the data line and the rising clock. With the 100 ns that the bus allows, a program that looks at one pin
// after the other takes normal bits for start conditions.
`timescale 1ns/1ps
module tb;
   parameter SETUP = 100;  localparam LOW = 1300, HIGH = 1200;
   reg clk = 0, rst_n = 0;  always #8.333 clk = ~clk;
   reg sda = 1, scl = 1;  reg [1:0] s1 = 3, s2 = 3;  always @(posedge clk) begin s1 <= {sda, scl}; s2 <= s1; end
   reg [15:0] cd, c [0:34];  reg [34:0] cw = 0;  wire [11:0] s;
   fabric u_fabric (clk, rst_n, {14'b0, s2}, s, cd, cw);
   integer k, i, n, starts = 0, stops = 0, bits = 0, wrong = 0;  reg [18:0] sent, got;  reg on = 0;
   always @(posedge clk) if (on) begin
      if (s[8]) starts = starts + 1;
      if (s[9]) stops = stops + 1;
      if (s[5]) begin got = {got[17:0], s[4]}; bits = bits + 1; end
   end
   task data(input v); begin #(LOW - SETUP) sda = v; #SETUP scl = 1; end endtask
   initial begin
      $readmemh("i2c_target.bit", c);
      repeat (5) @(posedge clk);
      rst_n = 1;
      for (k = 0; k < 35; k = k + 1) begin @(posedge clk); cd <= c[k]; cw <= 35'd1 << k; @(posedge clk); cw <= 0; end
      #2000 on = 1;
      for (n = 0; n < 200; n = n + 1) begin
         #($urandom % 97) sda = 0;  #600 scl = 0;                               // start
         sent = {$urandom, 1'b0};                                               // 18 bits, and the clock before the stop
         for (i = 18; i >= 0; i = i - 1) begin data(sent[i]); if (i > 0) #HIGH scl = 0; end
         #600 sda = 1;  #100 if (got !== sent) wrong = wrong + 1;  #LOW;         // stop
      end
      $display("I2C target, data settles %0d ns before the clock: 200 transfers, %0d starts, %0d stops, %0d bits, %0d transfers wrong",
               SETUP, starts, stops, bits, wrong);
      if (starts != 200 || stops != 200 || bits != 3800 || wrong != 0) $fatal(1, "FAIL I2C target");
      $display("PASS I2C target"); $finish;
   end
endmodule
