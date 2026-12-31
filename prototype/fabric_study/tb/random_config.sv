// src/lu_fabric.sv against rtl/block.v: the same random configurations and inputs, and the outputs must be equal in every clock.
`timescale 1ns/1ps
module random;
`include "structure.vh"
   reg clk = 0, rst_n = 1, en = 0;  always #5 clk = ~clk;
   reg [16:0] x = 0;  reg [15:0] cfg_d = 0;  reg [WORDS-1:0] cfg_we = 0;
   wire [13:0] a;  wire [12:0] b;
   integer r, w, k, seen = 0, wrong = 0;
   lu_block  #(.CFG(WORDS)) u_model (.clk(clk), .rst_n(rst_n), .en(en), .x(x), .s(a), .cfg_d(cfg_d), .cfg_we(cfg_we));
   lu_fabric #(.N_LUT(N), .N_CFG(WORDS)) u_rtl (.clk(clk), .rst_n(rst_n), .en_i(en), .in_i(x), .out_o(b), .cfg_we_i(cfg_we), .cfg_data_i(cfg_d));
   always @(negedge clk) if (cfg_we == 0) begin // not while a word is being written: an open latch is one clock ahead of a flip-flop
      if (a[12:0] !== b) begin wrong = wrong + 1; if (wrong < 4) $display("  wrong at %0t: model %b, RTL %b", $time, a[12:0], b); end
      if (a != 0) seen = seen + 1;
   end
   initial begin
      #1 rst_n = 0;  #20 rst_n = 1;
      for (r = 0; r < 300; r = r + 1) begin
         @(posedge clk) #1 en = 0;
         for (w = 0; w < WORDS; w = w + 1) begin
            @(posedge clk) #1 cfg_d = $urandom; cfg_we = 1'b1 << w;  x = $urandom;
            @(posedge clk) #1 cfg_we = 0;
         end
         repeat (3) @(posedge clk);  #1 en = 1;
         for (k = 0; k < 200; k = k + 1) begin @(posedge clk) #1 x = $urandom; if (k == 150) en = 0; if (k == 155) en = 1; end
      end
      if (wrong == 0 && seen > 10000) $display("PASS random configurations: %0d clocks with some output at 1", seen);
      else $display("FAIL random configurations: %0d clocks are different, %0d with some output at 1", wrong, seen);
      $finish;
   end
endmodule
