// One thread sends and another receives 64 words through the line units, while a third one keeps a UART bit time.
// The line coding comes from the generated configurations. +name=eth|usb|spi, +expect_bad for the corrupted ones.
`timescale 1ns/1ps
module tb;
   localparam T = 16.666, CFG = 35;
   reg clk = 0, rst_n = 0;  integer cyc = 0;
   always #(T/2) clk = ~clk;
   always @(posedge clk) if (rst_n) cyc <= cyc + 1;

   reg [8*8-1:0] name;  reg [8*64-1:0] cfg0;  reg usb, spi;
   reg [3:0] run = 0;
   reg [15:0] im [0:1023], dm [0:1023], id, dr;
   wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw, po, poe, rx0, rx1;  wire [7:0] ev;
   wire [3:0] l0, l1;  wire txe0, rxf0, txe1, rxf1;
   reg [9:0] div;  reg msb, syn;  reg [7:0] pat;
   reg [15:0] cd;  reg [CFG-1:0] cw0 = 0, cw1 = 0;

   reg miso = 0;  reg [1:0] sync = 0;           // the line comes back through a two-flop synchroniser
   always @(posedge clk) sync <= {sync[0], spi ? miso : l0[0]};

   wire regs = da[9];                           // line-unit registers from 0x200
   always @(posedge clk) begin
      id <= im[ia];
      if (rq) begin
         if (we && !regs) dm[da] <= dw;
         else if (!we) dr <= regs ? (da[1] ? rx1 : rx0) : dm[da];
      end
   end
   lu u_lu0 (clk, rst_n, {3'b0, sync[1]}, 4'b0, l0, cd, cw0, div, 4'd15, msb, 1'b1, run[1], syn, pat,
             rq && we && regs && !da[1], dw, 1'b0, 1'b0, txe0, rxf0, rx0, , 1'b0, 1'b0, 32'b0, 1'b0, 1'b0, );
   lu u_lu1 (clk, rst_n, {3'b0, sync[1]}, 4'b0, l1, cd, cw1, div, 4'd15, msb, 1'b0, run[1], syn, pat,
             1'b0, 16'b0, 1'b0, 1'b0, txe1, rxf1, rx1, , 1'b0, 1'b0, 32'b0, 1'b0, 1'b0, );
   seq u_seq (clk, rst_n, run, ia, id, rq, we, da, dw, dr, 16'hffff, po, poe, {4'b0, usb ? rxf1 : rxf0, txe0, 2'b0}, ev);

   // SPI device, mode 0: answers every word with the previous one inverted
   reg [15:0] ssh = 16'hA5C3, srx = 0;  integer sb = 0;
   initial #1 miso = ssh[15];
   always @(posedge l0[0]) if (spi) begin srx = {srx[14:0], l0[1]}; sb = sb + 1; end
   always @(negedge l0[0]) if (spi && sb > 0) begin ssh = (sb % 16 == 0) ? ~srx : ssh << 1; #8 miso = ssh[15]; end

   integer ue = 0, last = 0, mn = 99999, mx = 0;  reg p0 = 1;
   always @(posedge clk) if (run[2] && po[0] !== p0) begin
      if (ue > 0) begin if (cyc - last < mn) mn = cyc - last; if (cyc - last > mx) mx = cyc - last; end
      ue = ue + 1; last = cyc; p0 = po[0];
   end

   integer k, bad = 0, first;  reg [15:0] c0 [0:CFG-1], c1 [0:CFG-1], want;
   initial begin
      void'($value$plusargs("name=%s", name));  void'($value$plusargs("cfg=%s", cfg0));
      usb = (name == "usb");  spi = (name == "spi");
      $readmemh(usb ? "line_usb.hex" : "line.hex", im);
      $readmemh(cfg0, c0);  $readmemh("usb_rx.bit", c1);
      div = usb ? 40 : spi ? 4 : 6;  msb = spi;  syn = !spi;  pat = usb ? 8'h80 : 8'hD5;
      for (k = 0; k < 1024; k = k + 1) dm[k] = (k < 64) ? $urandom : 0;
      if (!spi) begin                           // preamble and start pattern, and a run of ones that forces bit stuffing
         dm[0] = usb ? 16'h0000 : 16'h5555;  dm[1] = usb ? 16'h8000 : 16'hD555;
         for (k = 5; k < 9; k = k + 1) dm[k] = 16'hFFFF;
      end
      dm[16'h10] = 130;  dm[16'h11] = 16'h55;   // the UART program shares the data memory, so words 16 and 17 are fixed
      repeat (5) @(posedge clk);
      rst_n = 1;
      for (k = 0; k < CFG; k = k + 1) begin
         @(posedge clk); cd <= c0[k]; cw0 <= 35'd1 << k;
         @(posedge clk); cw0 <= 0; cd <= c1[k]; cw1 <= 35'd1 << k;
         @(posedge clk); cw1 <= 0;
      end
      repeat (4) @(posedge clk);
      run <= 4'b0111;
      repeat (usb ? 64*16*46 : 64*16*div + 3000) @(posedge clk);
      first = spi ? 0 : 2;
      for (k = first; k < 62; k = k + 1) begin
         want = !spi ? dm[k] : (k == 0) ? 16'hA5C3 : ~dm[k-1];
         if (dm[256 + k - first] !== want) bad = bad + 1;
      end
      $display("line %0s: %0d words checked, %0d wrong | %0.1f Mbit/s on the line | UART %0d edges, %0d..%0d clk apart",
               name, 62 - first, bad, 60.0/div, ue, mn, mx);
      if ($test$plusargs("expect_bad")) begin if (bad == 0) $fatal(1, "FAIL line %0s: the corrupted configuration went unnoticed", name); end
      else if (bad != 0 || mn != 130 || mx != 130) $fatal(1, "FAIL line %0s", name);
      $display("PASS line %0s%0s", name, $test$plusargs("expect_bad") ? " (corrupted configuration detected)" : ""); $finish;
   end
endmodule
