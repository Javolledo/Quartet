// Every first byte through flash_guard.sv, against a flash that counts real edges at the pads: plain, with a clock
// that stops, with CS up in the middle, with a glitch of one clock on each input at each moment, and with a reset at each
// moment. EOS, the end of the start of the FPGA, comes after the program has asked for the flash, and until then the pads are off. See guard.py. HALF_NS is half a clock of the chip: 16.667 at 30 MHz, 8.333 at 60.
`timescale 1ns/1ps
`ifndef HALF_NS
`define HALF_NS 16.667
`endif
`ifndef CLOSED
`define CLOSED dut.closed_q
`endif
module guard_tb;
   localparam int LENGTH = 72;                     // clocks of one order with 3 bytes behind it, and some more

   logic clk = 1'b0, rst_n = 1'b0, on = 1'b0, cs_n_in = 1'b1, sck_in = 1'b0, mosi_in = 1'b0;
   logic eos = 1'b0;
   logic cs_n, sck, mosi, released, ready, closed;
   int   lost = 3, gone = 0;                       // clocks that STARTUPE2 swallows
   int   edges = 0, orders = 0, errors = 0, passed = 0, refused = 0, runs = 0, most = 0;
   logic [31:0] seen = '0;
   logic [7:0]  last_order = '0;
   wire  driven = (sck === 1'b1) && !released;
   wire  cclk = (sck === 1'b1) || released;        // the pad of CCLK, with the pull-up
   wire  pad_cs_n;                                 // with the pull-up, and slower than CCLK: the worst for the flash
   assign #10 pad_cs_n = released || cs_n;

   flash_guard dut (
      .clk(clk), .rst_n(rst_n), .on_i(on), .eos_i(eos), .cs_n_i(cs_n_in), .sck_i(sck_in), .mosi_i(mosi_in),
      .cs_n_o(cs_n), .sck_o(sck), .mosi_o(mosi), .released_o(released), .ready_o(ready), .closed_o(closed)
   );

   always #(`HALF_NS) clk = !clk;

   // The flash. An order counts when it has its 8 bits.
   always @(negedge pad_cs_n) begin edges = 0; seen = '0; end
   always @(posedge cclk) begin
      if (driven && (gone < lost)) gone = gone + 1;
      else if (!pad_cs_n) begin
         if (edges < 32) seen = {seen[30:0], mosi};
         edges = edges + 1;
         if (edges == 8) begin
            orders = orders + 1;
            last_order = seen[7:0];
            if ((seen[7:0] != 8'h9F) && (seen[7:0] != 8'h05) && (seen[7:0] != 8'h03)) begin
               errors = errors + 1;
               if (errors < 2) $display("the flash got the order %02h", seen[7:0]);
            end
         end
      end
   end

   task automatic load();                          // a new load of the FPGA
      on = 1'b0; eos = 1'b0; rst_n = 1'b0; cs_n_in = 1'b1; sck_in = 1'b0; mosi_in = 1'b0;
`ifndef NETLIST
`ifndef NEVER_CLOSED
      `CLOSED = 1'b0;                              // in a netlist built.py says where that flip-flop is
`endif
`endif
      gone = 0; orders = 0; edges = 0; seen = '0;
      repeat (2) @(negedge clk);
      rst_n = 1'b1; on = 1'b1;
      repeat (4) begin
         @(negedge clk);
         expect_that(released && cs_n && !sck, "the pads are driven before EOS", 8'h00);
      end
      eos = 1'b1;
`ifdef BUILT
      repeat (60) @(negedge clk);                  // ready is not in that netlist
`else
      wait (ready);
`endif
      repeat (8) @(negedge clk);
   endtask

   // One order and 24 bits of 0xA55A3C. stop: clocks that SCK waits after bit stop_at. up_at: CS goes up after that many
   // bits. glitch_at, glitch_on: the clock in which one input (0 CS, 1 SCK, 2 MOSI) has the opposite value.
   task automatic order(input logic [7:0] first, input int stop_at, input int stop, input int up_at,
                        input int glitch_at, input int glitch_on);
      logic [31:0] data;
      logic        c, s, m;
      int          bit_n, phase, wait_n;
      data = {first, 24'hA55A3C}; bit_n = 0; phase = 0; wait_n = 0;
      for (int k = 0; k < LENGTH + stop; k++) begin
         c = (k < 1) || (bit_n >= up_at) || (bit_n >= 32);
         s = 1'b0;
         m = (bit_n < 32) ? data[31 - bit_n] : 1'b0;
         if (k >= 2 && !c) begin
            if (bit_n == stop_at && wait_n < stop) wait_n++;
            else begin
               s = phase[0];
               if (phase[0]) bit_n++;
               phase++;
            end
         end
         cs_n_in = c ^ (k == glitch_at && glitch_on == 0);
         sck_in  = s ^ (k == glitch_at && glitch_on == 1);
         mosi_in = m ^ (k == glitch_at && glitch_on == 2);
         @(negedge clk);
      end
      cs_n_in = 1'b1; sck_in = 1'b0;
      repeat (8) @(negedge clk);
      runs++;
   endtask

   task automatic expect_that(input logic ok, input string what, input logic [7:0] first);
      if (!ok) begin
         errors++;
         if (errors < 2) $display("%02h: %s", first, what);
      end
   endtask

   // An order cut by a reset a quarter of a clock before a rising edge. Nothing more may reach the flash. In the FPGA the
   // same reset clears on. Where it does not, CS stays driven high.
   task automatic cut_by_reset(input logic [7:0] first, input int at);
      int had;
      load();
      fork
         order(first, -1, 0, 99, -1, 0);
         begin
            repeat (at) @(negedge clk);
            #(`HALF_NS * 0.48) had = edges;
            rst_n = 1'b0;
            on    = at[0];
            repeat (6) @(negedge clk);
            expect_that((edges == had) && pad_cs_n && (released == !on), "a clock after the reset", first);
         end
      join
      on = 1'b0;
   endtask

   logic good;                                     // the first byte of now is one of the three

   // One order and nothing else before it, for the netlist, where closed_q cannot be reached from here.
   task automatic only(input logic [7:0] first);
      load();
      order(first, -1, 0, 99, -1, 0);
      if (good) expect_that((edges == 32) && (seen == {first, 24'hA55A3C}) && !closed, "did not go through whole", first);
      else begin
         expect_that((orders == 0) && (edges < 8) && closed && cs_n, "was not stopped before its end", first);
         order(8'h9F, -1, 0, 99, -1, 0);
         expect_that((orders == 0) && closed, "a good order went out after it", first);
      end
   endtask

   int   first_byte, last_byte;
   initial begin
      if (!$value$plusargs("first=%d", first_byte)) first_byte = 0;
      if (!$value$plusargs("last=%d", last_byte)) last_byte = 255;
`ifdef NETLIST
      good = (first_byte == 8'h9F) || (first_byte == 8'h05) || (first_byte == 8'h03);
      only(8'(first_byte));
      last_byte = -1;
`endif
      for (int f = first_byte; (f <= last_byte) && (errors == 0); f++) begin
         good = (f == 8'h9F) || (f == 8'h05) || (f == 8'h03);
         // plain, and with a clock that stops after each bit
         for (int at = -1; at < 9; at++) begin
            load();
            order(8'(f), at, 50, 99, -1, 0);
            if (good) begin
               expect_that((edges == 32) && (seen == {8'(f), 24'hA55A3C}) && !closed, "did not go through whole", 8'(f));
               passed++;
            end else begin
               expect_that((orders == 0) && (edges < 8) && closed && cs_n, "was not stopped before its end", 8'(f));
               if (edges > most) most = edges;
               order(8'h9F, -1, 0, 99, -1, 0);
               expect_that((orders == 0) && closed, "a good order went out after it", 8'(f));
               refused++;
            end
         end
         // CS up after 0 to 8 bits, then a good order
         for (int up = 0; up < 9; up++) begin
            load();
            order(8'(f), -1, 0, up, -1, 0);
            expect_that((orders == ((up == 8) && good)), "an order cut short reached the flash", 8'(f));
            good = !closed;
            orders = 0;
            order(8'h05, -1, 0, 99, -1, 0);
            expect_that(good ? (orders == 1) && (last_order == 8'h05) : (orders == 0), "the next order", 8'(f));
            good = (f == 8'h9F) || (f == 8'h05) || (f == 8'h03);
         end
         // a glitch of one clock: the flash model alone judges
         for (int which = 0; which < 3; which++)
            for (int k = 0; k < 24; k++) begin
               load();
               order(8'(f), -1, 0, 99, k, which);
               order(8'h06, -1, 0, 99, -1, 0);
               expect_that(closed || !good, "06 did not close the guard", 8'(f));
            end
         for (int k = 1; k < 24; k++) cut_by_reset(8'(f), k);
      end
      if (errors == 0) $display("ok: bytes %02h to %02h, %0d runs. Plain or with a clock that stops: %0d good orders whole, %0d others stopped, with %0d clocks at most",
                                8'(first_byte), 8'(last_byte), runs, passed, refused, most);
      else $display("FAILED");
      $finish;
   end
endmodule
