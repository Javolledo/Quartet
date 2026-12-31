// Thread 0 waits with a limit: a pin that never changes, an event that never comes and an event that does come.
// Thread 1 counts events. Half of them arrive in the very clock in which it clears the flag, and none may be lost.
`timescale 1ns/1ps
module tb;
   localparam KICKS = 40;
   reg clk = 0, rst_n = 0;
   always #8.333 clk = ~clk;
   reg [15:0] im [0:1023], dm [0:1023], id, dr;
   wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw, po, poe;  wire [7:0] ev;
   always @(posedge clk) begin id <= im[ia]; if (rq) begin if (we) dm[da] <= dw; else dr <= dm[da]; end end

   reg kick = 0, armed = 0;
   wire cleared = u_seq.xv && u_seq.tX == 1 && u_seq.op == 4'hF && !u_seq.hold;
   seq u_seq (clk, rst_n, 4'b0011, ia, id, rq, we, da, dw, dr, 16'h0, po, poe, {3'b0, kick | (cleared & armed), 4'b0}, ev);
   always @(posedge clk) if (kick) armed <= 1; else if (cleared) armed <= 0;

   integer k;
   initial begin
      $readmemh("waits.hex", im);
      repeat (5) @(posedge clk);
      rst_n = 1;
      for (k = 0; k < KICKS; k = k + 1) begin repeat (50 + k % 4) @(posedge clk); kick <= 1; @(posedge clk) kick <= 0; end
      repeat (200) @(posedge clk);
      $display("waits: pin wait ran out=%0d after %0d clk | event wait ran out=%0d after %0d clk | event that arrives ran out=%0d | %0d events sent, %0d counted",
               dm[64], dm[65], dm[66], dm[67], dm[68], 2*KICKS, dm[72]);
      if (dm[64] !== 1 || dm[66] !== 1 || dm[68] !== 0 || dm[65] < 200 || dm[65] > 220 || dm[67] < 200 || dm[67] > 220) $fatal(1, "FAIL waits");
      if (dm[72] !== 2*KICKS) $fatal(1, "FAIL waits: events lost");
      $display("PASS waits"); $finish;
   end
endmodule
