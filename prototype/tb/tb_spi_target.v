// Line unit as SPI target. H = half period of the external clock, in clocks of the chip.
`timescale 1ns/1ps
module tb;
   localparam T = 16.666, CFG = 35;
   parameter H = 8;
   reg clk = 0, rst_n = 0;
   always #(T/2) clk = ~clk;

   reg sck = 0, mosi = 0, cs_n = 1, po = 0;  reg [2:0] a = 0, b = 0;  wire [3:0] l;
   always @(posedge clk) begin po <= l[0]; a <= {cs_n, mosi, sck}; b <= a; end   // output flop and synchroniser
   wire #10 miso = po;

   reg [15:0] cd, c [0:CFG-1], td;  reg [CFG-1:0] cw = 0;  reg wr = 0, en = 0;  wire txe, rxf;  wire [15:0] rx;
   lu u_lu (clk, rst_n, {1'b0, b}, 4'b0, l, cd, cw, 10'd1, 4'd15, 1'b1, 1'b1, en, 1'b0, 8'h0, wr, td, 1'b0, 1'b0, txe, rxf, rx, , 1'b0, 1'b0, 32'b0, 1'b0, 1'b0, );

   integer k, j, bad_out = 0, bad_in = 0, n = -1, r = 0;
   reg [15:0] mt [0:31], st [0:31], mr;
   always @(posedge clk) begin
      wr <= 0;
      if (txe) begin n = n + 1; td <= st[n+1]; wr <= 1; end
      if (rxf) begin if (rx !== mt[r]) bad_in = bad_in + 1; r = r + 1; end
   end
   initial begin
      $readmemh("spi_target.bit", c);
      for (k = 0; k < 32; k = k + 1) begin mt[k] = $urandom; st[k] = $urandom; end
      repeat (5) @(posedge clk);
      rst_n = 1;
      for (k = 0; k < CFG; k = k + 1) begin @(posedge clk); cd <= c[k]; cw <= 35'd1 << k; @(posedge clk); cw <= 0; end
      en <= 1;
      @(posedge clk) td <= st[0]; wr <= 1;
      repeat (20) @(posedge clk);
      repeat (8) begin #(H*T) sck = 1; #(H*T) sck = 0; end   // traffic for another target must not move the shifter
      #3 cs_n = 0;                              // the external clock is not aligned with ours
      repeat (20) @(posedge clk);
      #3;
      for (k = 0; k < 30; k = k + 1) begin
         for (j = 15; j >= 0; j = j - 1) begin mosi = mt[k][j]; #(H*T); sck = 1; mr = {mr[14:0], miso}; #(H*T); sck = 0; end
         if (mr !== st[k]) bad_out = bad_out + 1;
      end
      #2000;
      $display("SPI target at %0.2f MHz: %0d words in, %0d wrong | 30 words out, %0d wrong", 1000.0/(2*H*T), r, bad_in, bad_out);
      if (r != 30 || bad_in != 0 || (bad_out != 0) != (H < 6)) $fatal(1, "FAIL SPI target");
      if (H < 6) $display("KNOWN LIMIT SPI target: at this clock the output is late");
      else       $display("PASS SPI target");
      $finish;
   end
endmodule
