// Four programs at once: UART, SPI, I2C and a data mover. Checks bit times, sensor frames, timestamps, bus use and the
// clock of the I2C bus against the minimum times of its fast mode, also when the target stretches it.
`timescale 1ns/1ps
module tb;
   localparam T = 16.666;
   reg clk = 0, rst_n = 0;  integer cyc = 0;
   always #(T/2) clk = ~clk;
   always @(posedge clk) if (rst_n) cyc <= cyc + 1;

   // program and data memories, one port each
   reg [15:0] im [0:1023], dm [0:1023], id, dr;
   wire [9:0] ia, da;  wire rq, we;  wire [15:0] dw;
   integer busy = 0, burst_len = 0, burst_max = 0;
   always @(posedge clk) begin
      id <= im[ia];
      if (rq) begin if (we) dm[da] <= dw; else dr <= dm[da]; end
      if (rst_n) begin
         if (rq) begin busy = busy + 1; burst_len = burst_len + 1; if (burst_len > burst_max) burst_max = burst_len; end
         else burst_len = 0;
      end
   end

   wire [15:0] po, poe;  wire [7:0] ev;
   reg sda_target = 1, scl_target = 1, miso = 0;
   wire sda = (poe[5] ? po[5] : 1'b1) & sda_target, scl = (poe[6] ? po[6] : 1'b1) & scl_target;
   seq u_seq (clk, rst_n, 4'b1111, ia, id, rq, we, da, dw, dr, {9'd0, scl, sda, 1'b0, miso, 3'b0}, po, poe, 8'h0, ev);

   integer fail = 0;
   initial begin
      $readmemh("threads.hex", im);
      dm[16] = 130;  dm[17] = 16'h0055;          // UART: bit time, byte
      dm[32] = 3000; dm[33] = 16'hBE00;          // SPI: sample period, command
      dm[48] = 40;   dm[49] = 16'hD000;  dm[51] = 30;   // I2C: half low time, address 0x68, half high time
      repeat (5) @(posedge clk);
      rst_n = 1;
   end

   // UART: byte 0x55 toggles the line every bit, so every edge must be exactly 130 clocks apart
   integer ue = 0, last = 0, mn = 99999, mx = 0;  reg p0 = 1;
   always @(posedge clk) if (rst_n && po[0] !== p0) begin
      if (ue > 0) begin if (cyc - last < mn) mn = cyc - last; if (cyc - last > mx) mx = cyc - last; end
      ue = ue + 1; last = cyc; p0 = po[0];
   end

   // SPI sensor: three words per burst, all different
   integer burst = 0;  reg [47:0] sh;
   always @(negedge po[4]) if (rst_n) begin
      burst = burst + 1; sh = {16'(burst*7+1), 16'(burst*13+2), 16'(burst*29+3)}; miso = sh[47]; end
   always @(negedge po[1]) if (rst_n && !po[4]) begin sh = sh << 1; miso = sh[47]; end

   // I2C target at address 0x68
   reg [7:0] a8 = 0;  integer ib = -1, acks = 0;
   always @(negedge sda) if (rst_n && scl) ib = 0;
   always @(posedge scl) if (ib >= 0) begin if (ib < 8) a8 = {a8[6:0], sda}; ib = ib + 1; end
   always @(negedge scl)
      if (ib == 8 && a8[7:1] == 7'h68) begin sda_target = 0; acks = acks + 1; end
      else if (ib == 9) begin sda_target = 1; ib = -1; end
   always @(negedge scl) if (ib >= 0 && acks % 4 == 1) begin scl_target = 0; #3001 scl_target = 1; end   // slow target
   real tup = 0, tdn = 0, lowmin = 1e9, highmin = 1e9, permin = 1e9;
   always @(posedge scl) if (rst_n) begin
      if (tdn > 0 && $realtime - tdn < lowmin) lowmin = $realtime - tdn;
      if (tup > 0 && $realtime - tup < permin) permin = $realtime - tup;
      tup = $realtime; end
   always @(negedge scl) if (rst_n) begin if (tup > 0 && $realtime - tup < highmin) highmin = $realtime - tup; tdn = $realtime; end

   // host: on event 7 reads the published bank and checks it
   reg e7 = 0;  integer fr = 0, bad = 0, b, dtmin = 99999, dtmax = 0, dt;  reg [15:0] lts;
   always @(posedge clk) if (rst_n) begin
      e7 <= ev[7];
      if (ev[7] && !e7) begin
         b = dm[63]; fr = fr + 1;
         if (dm[b+1] !== 16'(fr*7+1) || dm[b+2] !== 16'(fr*13+2) || dm[b+3] !== 16'(fr*29+3)) bad = bad + 1;
         if (fr > 1) begin dt = 16'(dm[b] - lts); if (dt < dtmin) dtmin = dt; if (dt > dtmax) dtmax = dt; end
         lts = dm[b];
         force u_seq.ev[7] = 0;
      end else release u_seq.ev[7];
   end

   initial begin
      #6000000;
      $display("threads: UART %0d edges, %0d..%0d clk apart | %0d frames, %0d wrong, timestamps %0d..%0d clk apart | %0d I2C acks, clock low %0.0f ns, high %0.0f ns, period %0.0f ns at least | data port busy %0.1f%%, longest burst %0d",
               ue, mn, mx, fr, bad, dtmin, dtmax, acks, lowmin, highmin, permin, 100.0*busy/cyc, burst_max);
      if (mn != 130 || mx != 130 || ue < 2000 || fr < 100 || bad != 0 || dtmin != 3000 || dtmax != 3000 || acks < 100 || lowmin < 1300 || highmin < 600 || permin < 2500) $fatal(1, "FAIL threads");
      $display("PASS threads"); $finish;
   end
endmodule
