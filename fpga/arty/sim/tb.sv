// top.sv of the Arty between a JTAG adapter and the model of the Ethernet PHY.
`timescale 1ns/1ps

module tb;
   parameter integer FAULT     = 0;                // of the model: an error on purpose
   parameter real    SECOND_NS = 3.0e5;            // a second of the negotiation

   localparam [31:0] TAP_IDCODE = 32'h0362D093;    // XC7A35T

   reg  tck = 1'b0, tms = 1'b1, tdi = 1'b0;
   reg  tdo = 1'b0;
   reg  clk100 = 1'b0;
   wire [3:0] led;

   always #5 clk100 = !clk100;

   wire        mdc, mdio, ref_clk, phy_rst_n, tx_en, link, sent_valid;
   wire [15:0] sent;
   integer     errors;
   reg  [7:0]  strap      = 8'b10000001;           // RX_ER, RX_DV, CRS, RXD3-0, COL, as the board has them
   reg         partner_on = 1'b1;
   reg  [15:0] partner    = 16'h81E1;              // an adapter of 1000 Mb/s: with next pages, no pause

   pullup (weak1) u_r193 (mdio);

   top dut (
      .clk100_i(clk100),
      .eth_mdio_io(mdio),
      .eth_mdc_o(mdc),
      .eth_ref_clk_o(ref_clk),
      .eth_rst_n_o(phy_rst_n),
      .eth_tx_en_o(tx_en),
      .eth_strap_i(strap),
      .led_o(led)
   );

   dp83848_model #(
      .SECOND_NS(SECOND_NS),
      .FAULT(FAULT)
   ) u_phy (
      .x1(ref_clk),
      .rst_n(phy_rst_n),
      .mdc(mdc),
      .mdio(mdio),
      .tx_en(tx_en),
      .strap_i(strap[4:0]),
      .partner_on_i(partner_on),
      .partner_i(partner),
      .sent_o(sent),
      .sent_valid_o(sent_valid),
      .link_o(link),
      .errors_o(errors)
   );

`include "tap.svh"
endmodule
