// Hot reload through the host port: thread 1 is halted and gets a new program over SPI while the other three keep running.
// The host only uses fetch slots of the halted thread and idle slots of the data port, so the running threads cannot notice.
`timescale 1ns/1ps
module tb;
   localparam T = 16.666, WORDS = 7, H = 100;    // H: half period of the host clock in ns, 5 MHz
   reg clk = 0, rst_n = 0;  integer cyc = 0;
   always #(T/2) clk = ~clk;
   always @(posedge clk) if (rst_n) cyc <= cyc + 1;

   reg [3:0] run = 4'b1111;
   reg [15:0] im [0:1023], dm [0:1023], patch [0:1023], id, dr;
   wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw;

   // host port and arbitration: 0x000 data memory, 0x800 program memory, 0xC00 run bits
   reg sck = 0, cs_n = 1, mosi = 0;  wire miso, hreq, hwe, herr;  wire [11:0] ha;  wire [15:0] hd;
   wire hgnt = hreq && (ha[11:10] == 2 ? !run[u_seq.tF] : ha[11:10] == 0 ? !rq : 1'b1);
   reg hsel = 0;  integer written = 0, waited = 0;
   host u_host (clk, rst_n, sck, cs_n, mosi, miso, hreq, hwe, ha, hd, hgnt, hsel ? id : dr, herr);
   always @(posedge clk) begin
      hsel <= ha[11];
      if (hreq && !hgnt) waited = waited + 1;
      if (hgnt && ha[11:10] == 2) begin if (hwe) begin im[ha[9:0]] <= hd; written = written + 1; end else id <= im[ha[9:0]]; end
      else id <= im[ia];
      if (rq) begin if (we) dm[da] <= dw; else dr <= dm[da]; end
      else if (hgnt && ha[11:10] == 0) begin if (hwe) dm[ha[9:0]] <= hd; else dr <= dm[ha[9:0]]; end
      if (hgnt && ha[11:10] == 3 && hwe) run <= hd[3:0];
   end
   reg [15:0] back;
   task word(input [15:0] w);
      integer i;
      for (i = 15; i >= 0; i = i - 1) begin mosi = w[i]; #H sck = 1; back = {back[14:0], miso}; #H sck = 0; end
   endtask
   task open(input [15:0] c);  begin #H cs_n = 0; #H word(c); end endtask
   task close;                 begin #H cs_n = 1; #(4*H); end endtask

   wire [15:0] po, poe;  wire [7:0] ev;
   seq u_seq (clk, rst_n, run, ia, id, rq, we, da, dw, dr, 16'hffff, po, poe, 8'h0, ev);

   // a running thread must always receive the instruction that it asked for
   reg [9:0] ia_q;  integer wrong_fetch = 0;
   always @(posedge clk) begin ia_q <= ia; if (rst_n && cyc > 4 && run[u_seq.tD] && id !== im[ia_q]) wrong_fetch = wrong_fetch + 1; end

   integer ue = 0, last = 0, mn = 99999, mx = 0;  reg p0 = 1;
   always @(posedge clk) if (rst_n && po[0] !== p0) begin
      if (ue > 0) begin if (cyc - last < mn) mn = cyc - last; if (cyc - last > mx) mx = cyc - last; end
      ue = ue + 1; last = cyc; p0 = po[0];
   end
   integer se = 0, sl = 0, smn = 99999, smx = 0;  reg p1 = 1, meas = 0;
   always @(posedge clk) if (meas && po[1] !== p1) begin
      if (se > 1) begin if (cyc - sl < smn) smn = cyc - sl; if (cyc - sl > smx) smx = cyc - sl; end
      se = se + 1; sl = cyc; p1 = po[1];
   end

   integer k, bad = 0;
   initial begin
      $readmemh("threads.hex", im);  $readmemh("square.hex", patch);
      dm[16] = 130; dm[17] = 16'h0055; dm[32] = 3000; dm[33] = 16'hBE00; dm[48] = 40; dm[49] = 16'hD000; dm[51] = 30;
      repeat (5) @(posedge clk);
      rst_n = 1;
      #1000003;
      open(16'h8C00); word(16'b1101); close;                                        // halt thread 1
      open(16'h8900); for (k = 0; k < WORDS; k = k + 1) word(patch[256+k]); close;  // write its program at 0x100
      open(16'h0900); word(0);                                                      // and read it back
      for (k = 0; k < WORDS; k = k + 1) begin word(0); if (back !== patch[256+k]) bad = bad + 1; end
      close;
      open(16'h0010); word(0); word(0); if (back !== 130) bad = bad + 1; word(0); if (back !== 16'h55) bad = bad + 1; close;
      open(16'h8C00); word(16'b1111); close;
      p1 = po[1]; meas = 1;
      #1500000;
      $display("reload: %0d words written over SPI, %0d wrong on read-back, %0d clk waiting for a free slot, %0d fetches disturbed | UART %0d edges, %0d..%0d clk apart | new program %0d edges, %0d..%0d clk apart",
               written, bad, waited, wrong_fetch, ue, mn, mx, se, smn, smx);
      if (written != WORDS || bad != 0 || wrong_fetch != 0 || herr || mn != 130 || mx != 130 || se < 500 || smn != 100 || smx != 100) $fatal(1, "FAIL reload");
      $display("PASS reload"); $finish;
   end
endmodule
