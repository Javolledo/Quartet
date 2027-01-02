// top.sv between a JTAG adapter (tck, tms, tdi, tdo) and the four wires of the Pi, which are wires.v.
`timescale 1ns/1ps

module tb #(
   parameter integer CLK_DIV = 40                  // of top.sv: the chip runs at 1200 MHz / CLK_DIV
);
   reg  tck = 1'b0, tms = 1'b1, tdi = 1'b0;
   reg  tdo = 1'b0;
   reg  clk200 = 1'b0;
   wire [3:0] led;

   always #2.5 clk200 = !clk200;

   wires #(.WIRES(4), .DEVICES(2)) bus();
   // The flash of the card: 0 CS, 1 CCLK, 2 MOSI, 3 MISO, 4 WP, 5 HOLD. Device 0 is the model.
   wires #(.WIRES(6), .DEVICES(1)) flash();
   assign flash.pin[1].node = dut.u_startup.cclk;

   top #(.CLK_DIV(CLK_DIV)) dut (
      .clk200_p_i(clk200),
      .clk200_n_i(~clk200),
      .pi_io({bus.pin[3].node, bus.pin[2].node, bus.pin[1].node, bus.pin[0].node}),
      .led_o(led),
      .flash_cs_n_o(flash.pin[0].node),
      .flash_mosi_o(flash.pin[2].node),
      .flash_miso_i(flash.pin[3].node),
      .flash_wp_n_o(flash.pin[4].node),
      .flash_hold_n_o(flash.pin[5].node)
   );

   localparam [31:0] TAP_IDCODE = 32'h13636093;    // XC7A200T
`include "tap.svh"
endmodule
