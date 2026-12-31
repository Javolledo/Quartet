// A complete Ethernet frame at 10 Mbit/s between two line units: preamble, start pattern, 60 bytes and CRC-32,
// sent by one thread and received by another without a gap between words. The receiver sees the line through a delay that
// drifts (+ppm) and changes at random on every edge (+jit, in ps), as if the sender had its own clock.
`timescale 1ns/1ps
module tb;
   localparam CFG = 35;
   reg clk = 0, rst_n = 0;
   always #8.333 clk = ~clk;
   reg [15:0] im [0:1023], dm [0:1023], id, dr, cd, c [0:CFG-1];  reg [CFG-1:0] cw = 0;  reg [3:0] run = 0;
   wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw, po, poe, rx1;  wire [7:0] ev;
   wire [3:0] l0, l1;  wire txe0, rxf1;  wire [1:0] f1;  wire [31:0] crc1;
   reg [1:0] sync = 0;  reg [5:0] ctl = 0;  reg cwe = 0, ca = 0, cinit = 0;  reg [31:0] cdat = 0;
   wire regs = da[9];
   reg cable = 0;  integer phase = 0, jit = 0, ppm = 0;  real d;
   initial begin void'($value$plusargs("phase=%d", phase)); void'($value$plusargs("jit=%d", jit)); void'($value$plusargs("ppm=%d", ppm)); end
   always @(l0[0]) begin
      d = 40.0 + phase/1000.0 + $realtime*ppm*1.0e-6 + ($itor($urandom_range(2*jit)) - $itor(jit))/1000.0;
      cable <= #(d) l0[0];
   end
   always @(posedge clk) begin
      sync <= {sync[0], cable};
      id <= im[ia];
      if (rq) begin
         if (we && !regs) dm[da] <= dw;
         else if (we && da[2:0] == 4) ctl <= dw[5:0];
         else if (!we) dr <= !regs ? dm[da] : da[2:0] == 3 ? rx1 : da[2:0] == 6 ? crc1[31:16] : crc1[15:0];
      end
   end
   lu u_lu0 (clk, rst_n, 4'b0, ctl[3:0], l0, cd, cw, 10'd6, 4'd15, 1'b0, 1'b1, 1'b0, 1'b0, 8'hD5, rq && we && regs && da[2:0] == 0, dw,
             ctl[4], ctl[5], txe0, , , , cwe, ca, cdat, cinit, 1'b0, );
   lu u_lu1 (clk, rst_n, {3'b0, sync[1]}, 4'b0, l1, cd, cw, 10'd6, 4'd15, 1'b0, 1'b0, run[1], 1'b1, 8'hD5, 1'b0, 16'b0,
             1'b0, 1'b0, , rxf1, rx1, f1, cwe, ca, cdat, cinit, 1'b1, crc1);
   seq u_seq (clk, rst_n, run, ia, id, rq, we, da, dw, dr, 16'hffff, po, poe, {3'b0, f1[0], rxf1, txe0, 2'b0}, ev);

   // the line must not pause: the longest time without a transition is one bit
   integer cyc = 0, last = 0, gap = 0, nt = 0;  reg q = 0;
   always @(posedge clk) begin
      cyc <= cyc + 1; q <= l0[0];
      if (l0[1] && q !== l0[0]) begin if (nt > 0 && cyc - last > gap) gap = cyc - last; last = cyc; nt = nt + 1; end
   end
   integer k, j, bad = 0;  reg [31:0] fcs;
   initial begin
      $readmemh("frame.hex", im);  $readmemh("eth.bit", c);
      for (k = 0; k < 1024; k = k + 1) dm[k] = 0;
      for (k = 0; k < 3; k = k + 1) dm[k] = 16'h5555;
      dm[3] = 16'hD555;
      for (k = 4; k < 34; k = k + 1) dm[k] = $urandom;
      fcs = 32'hFFFFFFFF;                       // reference CRC, computed the reflected way
      for (k = 4; k < 34; k = k + 1) for (j = 0; j < 16; j = j + 1)
         fcs = (fcs >> 1) ^ ((fcs[0] ^ dm[k][j]) ? 32'hEDB88320 : 32'h0);
      fcs = ~fcs;
      repeat (5) @(posedge clk);
      rst_n = 1;
      for (k = 0; k < CFG; k = k + 1) begin @(posedge clk); cd <= c[k]; cw <= 35'd1 << k; @(posedge clk); cw <= 0; end
      @(posedge clk) cwe <= 1; ca <= 0; cdat <= 32'h04C11DB7;
      @(posedge clk) ca <= 1; cdat <= 32'hFFFFFFFF;
      @(posedge clk) cwe <= 0; cinit <= 1;
      @(posedge clk) cinit <= 0;
      repeat (100) @(posedge clk);
      run <= 4'b0011;
      repeat (5000) @(posedge clk);
      for (k = 0; k < 30; k = k + 1) if (dm[256+k] !== dm[4+k]) bad = bad + 1;
      $display("frame, edges moved up to %0d ps, %0d ppm: %0d of 30 payload words wrong | CRC received %h, reference %h | CRC left in the receiver %h | longest time without a transition %0d clk",
               jit, ppm, bad, {dm[287], dm[286]}, fcs, {dm[288], dm[289]}, gap);
      if (bad != 0 || {dm[287], dm[286]} !== fcs || {dm[288], dm[289]} !== 32'hC704DD7B || gap != 6 || !ev[7]) $fatal(1, "FAIL frame");
      $display("PASS frame"); $finish;
   end
endmodule
