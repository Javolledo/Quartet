// ----------------------------------------------------------------------------
// Module    : top
// Purpose   : the chip on a Digilent Arty A7-35T, as the station of the Ethernet PHY of the board: MDIO.
// Interface : JTAG USER1 is the host port of the chip, USER2 the registers of this top: the layout of acorn_pkg, as on
//             the Acorn. Wire 0 is MDC and wire 1 MDIO, both released until a program connects them. The bit C_FLASH,
//             which on the Acorn gives the flash to the chip, holds the PHY in reset here. Nothing of the flash of the
//             board is in this design. led_o: 0 beats at about 1 Hz, 1 the chip is out of reset, 2 host command, 3 irq.
//             The strap balls are only inputs, without a pull: a ball that no design names gets a pull-down, and that
//             could change the address of the PHY. eth_tx_en_o stays at 0, so the PHY sends no packet.
//             This is the only place that names the chip.
// Latency   : to a wire, one clock more than the chip alone.
// ----------------------------------------------------------------------------
module top #(
   parameter int unsigned CLK_DIV = 48             // the clock is 1200 MHz / CLK_DIV = 25 MHz, for acorn.py. Fixed here
) (
   input  logic       clk100_i,
   inout  wire        eth_mdio_io,                 // waive L-01: a bidirectional pad has to be a net
   output wire        eth_mdc_o,                   // a net, because a released pad has to be one
   output logic       eth_ref_clk_o,               // X1 of the PHY, 25 MHz
   output logic       eth_rst_n_o,
   output logic       eth_tx_en_o,
   input  logic [7:0] eth_strap_i,                 // RX_ER, RX_DV, CRS, RXD3, RXD2, RXD1, RXD0, COL
   output logic [3:0] led_o
);

   localparam int unsigned N_CLUSTER  = 2;
   localparam int unsigned BEAT_BIT   = 24;        // about 0.75 Hz
   localparam int unsigned RESET_W    = 10;        // the PHY stays in reset for 2^(RESET_W-1) clocks = 20 us
   localparam int unsigned N_STRAP    = 8;
   localparam int unsigned N_ADDR     = 5;         // of them, from bit 0: the address of the PHY
   localparam logic [N_ADDR-1:0]         ADDR_OK = N_ADDR'(1);
   localparam logic [N_STRAP-N_ADDR-1:0] MODE_OK = 3'b100;      // auto-MDIX, MII, LED mode 2: R194 pulls CRS down

   logic                             clk, locked, rst_n;
   logic                             tck, tdi, shift, capture, update, sel1, sel2;
   logic                             rise, jbit, jshift, jcapture, jupdate;
   logic [1:0]                       jsel;
   logic                             cs_n, sck, mosi, regs_tdo, run;
   logic [acorn_pkg::CTRL_W-1:0]     ctrl;
   logic [acorn_pkg::REG_W-1:0]      status;
   logic [acorn_pkg::N_WIRE-1:0]     pad_i, pad_o, pad_t, pad_level;
   logic [acorn_pkg::N_UI-1:0]       ui;
   logic [7:0]                       ui_in, uo_out, uio_in, uio_out, uio_oe;
   logic [acorn_pkg::EDGE_W-1:0]     edges;
   logic [acorn_pkg::TIME_W-1:0]     stamp, now;
   logic                             phy_hold, mdio_pad, addr_ok_q, mode_ok_q;
   logic [RESET_W-1:0]               cnt_reset_q, cnt_reset_next;
   logic [N_STRAP-1:0]               strap_pad, strap;

   arty_clock u_arty_clock (
      .clk100_i(clk100_i),
      .clk_o(clk),
      .locked_o(locked)
   );

   reset_sync u_reset_sync (
      .clk(clk),
      .rst_n(locked),
      .rst_n_o(rst_n)
   );

   BSCANE2 #(
      .JTAG_CHAIN(1)
   ) u_bscan_host (
      .TCK(tck),
      .TDI(tdi),
      .SHIFT(shift),
      .CAPTURE(capture),
      .UPDATE(update),
      .SEL(sel1),
      .TDO(uo_out[3]),                             // MISO of the host port
      .DRCK(),
      .RESET(),
      .RUNTEST(),
      .TMS()
   );

   BSCANE2 #(
      .JTAG_CHAIN(2)
   ) u_bscan_regs (
      .SEL(sel2),
      .TDO(regs_tdo),
      .TCK(),
      .TDI(),
      .SHIFT(),
      .CAPTURE(),
      .UPDATE(),
      .DRCK(),
      .RESET(),
      .RUNTEST(),
      .TMS()
   );

   jtag_sample u_jtag_sample (
      .clk(clk),
      .rst_n(rst_n),
      .tck_i(tck),
      .tdi_i(tdi),
      .shift_i(shift),
      .capture_i(capture),
      .update_i(update),
      .sel_i({sel2, sel1}),
      .rise_o(rise),
      .bit_o(jbit),
      .shift_o(jshift),
      .capture_o(jcapture),
      .update_o(jupdate),
      .sel_o(jsel)
   );

   jtag_spi u_jtag_spi (
      .clk(clk),
      .rst_n(rst_n),
      .sel_i(jsel[0]),
      .capture_i(jcapture),
      .update_i(jupdate),
      .shift_i(jshift),
      .rise_i(rise),
      .bit_i(jbit),
      .cs_n_o(cs_n),
      .sck_o(sck),
      .mosi_o(mosi)
   );

   jtag_regs u_jtag_regs (
      .clk(clk),
      .rst_n(rst_n),
      .sel_i(jsel[1]),
      .capture_i(jcapture),
      .update_i(jupdate),
      .shift_i(jshift),
      .rise_i(rise),
      .bit_i(jbit),
      .status_i(status),
      .tdo_o(regs_tdo),
      .ctrl_o(ctrl),
      .run_o(run)
   );

   wire_matrix u_wire_matrix (
      .clk(clk),
      .rst_n(rst_n),
      .ctrl_i(ctrl),
      .uo_i(uo_out),
      .uio_out_i(uio_out),
      .uio_oe_i(uio_oe),
      .pad_i(pad_i),
      .pad_o(pad_o),
      .pad_t_o(pad_t),
      .uio_in_o(uio_in),
      .ui_o(ui)
   );

   // ---- the PHY

   IOBUF u_iobuf_mdio (
      .IO(eth_mdio_io),
      .I(pad_o[1]),
      .O(mdio_pad),
      .T(pad_t[1])
   );

   OBUFT u_obuft_mdc (
      .O(eth_mdc_o),
      .I(pad_o[0]),
      .T(pad_t[0])
   );

   assign pad_i = {2'b11, mdio_pad, 1'b0};         // MDC is only an output

   assign eth_ref_clk_o = clk;
   assign eth_tx_en_o   = 1'b0;

   for (genvar s = 0; s < N_STRAP; s++) begin : g_strap
      IBUF u_ibuf (
         .O(strap_pad[s]),
         .I(eth_strap_i[s])
      );
   end

   input_sync #(
      .W(N_STRAP)
   ) u_strap_sync (
      .clk(clk),
      .pin_i(strap_pad),
      .level_o(strap)
   );

   // The top bit of the counter is the reset of the PHY. While it is low, the straps are noted.
   assign phy_hold = ctrl[acorn_pkg::C_FLASH];

   always_comb begin : p_reset_next
      cnt_reset_next = cnt_reset_q;
      if (phy_hold) begin
         cnt_reset_next = '0;
      end else if (!cnt_reset_q[RESET_W-1]) begin
         cnt_reset_next = cnt_reset_q + RESET_W'(1);
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_phy
      if (!rst_n) begin
         cnt_reset_q <= '0;
         addr_ok_q   <= 1'b0;
         mode_ok_q   <= 1'b0;
      end else begin
         cnt_reset_q <= cnt_reset_next;
         if (!cnt_reset_q[RESET_W-1]) begin
            addr_ok_q <= strap[N_ADDR-1:0] == ADDR_OK;
            mode_ok_q <= strap[N_STRAP-1:N_ADDR] == MODE_OK;
         end
      end
   end

   assign eth_rst_n_o = cnt_reset_q[RESET_W-1];

   assign ui_in = {ui, mosi, sck, cs_n};

   tt_um_javolledo_quartet #(
      .N_CLUSTER(N_CLUSTER)
   ) u_chip (
      .ui_in(ui_in),
      .uo_out(uo_out),
      .uio_in(uio_in),
      .uio_out(uio_out),
      .uio_oe(uio_oe),
      .ena(1'b1),
      .clk(clk),
      .rst_n(run)
   );

   pin_meter u_pin_meter (
      .clk(clk),
      .rst_n(rst_n),
      .sel_i(ctrl[acorn_pkg::C_METER +: 3]),
      .uo_i(uo_out),
      .edges_o(edges),
      .stamp_o(stamp),
      .time_o(now)
   );

   input_sync #(
      .W(acorn_pkg::N_WIRE)
   ) u_status_sync (
      .clk(clk),
      .pin_i(pad_i),
      .level_o(pad_level)
   );

   // Layout: that of the Acorn, see arty.py. Above CLK_DIV: the PHY is held, it is out of reset, its address strap and
   // its mode straps were right at the last reset, and a 0, because there is no flash here.
   assign status = {1'b0, 1'b0, mode_ok_q, addr_ok_q, eth_rst_n_o, phy_hold, acorn_pkg::DIV_W'(CLK_DIV),
                    ctrl[acorn_pkg::C_FLASH-1:0], stamp, edges, pad_level, uo_out, uio_oe, uio_in, run,
                    acorn_pkg::MAGIC};

   assign led_o = {uo_out[2], !cs_n, run, now[BEAT_BIT]};

endmodule
