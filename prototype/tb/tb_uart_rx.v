// UART receiver made only of thread instructions. The sender has its own clock, SKEW per thousand slower than ours.
`timescale 1ns/1ps
module tb;
   parameter BIT = 130, SKEW = 15;
   localparam T = 16.666;
   reg clk = 0, rst_n = 0;  always #(T/2) clk = ~clk;
   reg [15:0] im [0:1023], dm [0:1023], id, dr;  wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw, po, poe;  wire [7:0] ev;
   always @(posedge clk) begin id <= im[ia]; if (rq) begin if (we) dm[da] <= dw; else dr <= dm[da]; end end
   reg rx = 1;
   seq u_seq (clk, rst_n, 4'b0001, ia, id, rq, we, da, dw, dr, {12'h0, rx, 3'h0}, po, poe, 8'h0, ev);
   real bt;  integer k, j, bad = 0;  reg [7:0] b [0:63];
   initial begin
      $readmemh("uart_rx.hex", im);
      for (k = 0; k < 1024; k = k + 1) dm[k] = 0;
      dm[16] = BIT;  dm[18] = BIT + BIT/2 - 10;
      bt = BIT * T * (1.0 + SKEW/1000.0);
      repeat (5) @(posedge clk);
      rst_n = 1;
      #(40*T + 3);
      for (k = 0; k < 64; k = k + 1) begin
         b[k] = $urandom;
         rx = 0;  #bt;  for (j = 0; j < 8; j = j + 1) begin rx = b[k][j]; #bt; end  rx = 1;  #bt;
         if (k % 4 == 3) #(bt * ($urandom % 5) + 7);
      end
      #(20*bt);
      for (k = 0; k < 64; k = k + 1) if (dm[256+k][15:8] !== b[k]) bad = bad + 1;
      $display("UART receiver at %0.0f baud, sender off by %0d per thousand: 64 bytes, %0d wrong", 60e6/BIT, SKEW, bad);
      if (bad != 0) $fatal(1, "FAIL UART receiver");
      $display("PASS UART receiver"); $finish;
   end
endmodule
