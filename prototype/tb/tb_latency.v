// Clocks from a change of a pin, or from an event, to the change of an output made by a thread. 200 random phases.
`timescale 1ns/1ps
module tb;
   reg clk = 0, rst_n = 0;
   always #8.333 clk = ~clk;
   reg [15:0] im [0:1023], id;
   wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw, po, poe;  wire [7:0] ev;
   always @(posedge clk) id <= im[ia];
   reg kick = 0, pin = 0, use_pin;
   seq u_seq (clk, rst_n, 4'b0001, ia, id, rq, we, da, dw, 16'h0, {12'h0, pin, 3'h0}, po, poe, {3'b0, kick, 4'b0}, ev);
   integer k, n, mn = 999, mx = 0;
   initial begin
      use_pin = $test$plusargs("pin");
      if (use_pin) $readmemh("answer_pin.hex", im); else $readmemh("answer_event.hex", im);
      repeat (5) @(posedge clk);
      rst_n = 1;
      repeat (60) @(posedge clk);
      for (k = 0; k < 200; k = k + 1) begin
         repeat (40 + $urandom % 9) @(posedge clk);
         if (use_pin) pin <= 1; else kick <= 1;
         @(posedge clk); kick <= 0; n = 1;
         #1; while (po[1] !== 1) begin @(posedge clk); #1 n = n + 1; end
         if (n < mn) mn = n;
         if (n > mx) mx = n;
         repeat (30) @(posedge clk);
         pin <= 0;
         repeat (30) @(posedge clk);
      end
      if (use_pin) $display("latency: a thread answers a pin in %0d..%0d clk", mn, mx);
      else         $display("latency: a thread answers an event in %0d..%0d clk", mn, mx);
      if (mx > 10 || mn < 5) $fatal(1, "FAIL latency");
      $display("PASS latency"); $finish;
   end
endmodule
