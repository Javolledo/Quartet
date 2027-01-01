// ----------------------------------------------------------------------------
// Module    : top
// Purpose   : the chip on a SQRL Acorn CLE-215+: pads, clock, resets, JTAG and one instance of the chip.
// Interface : pi_io[0] to [3] are the balls J2, K2, J5, H5: the four wires to the Raspberry Pi 5 (P2 connector).
//             JTAG USER1 is the host port of the chip, USER2 the registers of this top (acorn_pkg). led_o are the
//             four LEDs of the card: 0 beats at about 1 Hz, 1 the chip is out of reset, 2 host command, 3 irq.
//             The flash_ pins and CCLK, behind STARTUPE2, are the configuration flash of the card. Only flash_guard
//             drives them, and they are released until a program asks for them.
//             This is the only place that names the chip.
// Latency   : to a wire, one clock more than the chip alone.
// ----------------------------------------------------------------------------
module top #(
   parameter int unsigned CLK_DIV = 40             // clock of the chip: 1200 MHz / CLK_DIV = 30 MHz. See PLAN.md, timing
) (
   input  logic       clk200_p_i,
   input  logic       clk200_n_i,
   inout  wire  [3:0] pi_io,                       // waive L-01: a bidirectional pad has to be a net
   output logic [3:0] led_o,
   output wire        flash_cs_n_o,                // nets, because a released pad has to be one
   output wire        flash_mosi_o,
   input  logic       flash_miso_i,
   output wire        flash_wp_n_o,
   output wire        flash_hold_n_o
);

   localparam int unsigned N_CLUSTER = 2;
   localparam int unsigned BEAT_BIT  = 25;         // about 0.5 to 1 Hz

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
   logic                             flash_on, flash_ready, flash_closed, flash_released, flash_miso, eos, eos_level;
   logic                             flash_cs_n, flash_sck, flash_mosi;
   logic [2:0]                       flash_in;     // CS, SCK, MOSI of the chip. A pin that it does not drive is idle
   logic [acorn_pkg::N_UI-1:0]       ui_flash;

   clock_gen #(
      .OUT_DIV(CLK_DIV)
   ) u_clock_gen (
      .clk200_p_i(clk200_p_i),
      .clk200_n_i(clk200_n_i),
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

   for (genvar w = 0; w < acorn_pkg::N_WIRE; w++) begin : g_pad
      IOBUF u_iobuf (
         .IO(pi_io[w]),
         .I(pad_o[w]),
         .O(pad_i[w]),
         .T(pad_t[w])
      );
   end

   // ---- the flash of the card

   assign flash_on    = ctrl[acorn_pkg::C_FLASH];
   assign flash_in[2] = uio_out[acorn_pkg::FLASH_CS] || !uio_oe[acorn_pkg::FLASH_CS];
   assign flash_in[1] = uio_out[acorn_pkg::FLASH_CK] && uio_oe[acorn_pkg::FLASH_CK];
   assign flash_in[0] = uio_out[acorn_pkg::FLASH_SI] && uio_oe[acorn_pkg::FLASH_SI];

   flash_guard u_flash_guard (
      .clk(clk),
      .rst_n(rst_n),
      .on_i(flash_on),
      .eos_i(eos_level),
      .cs_n_i(flash_in[2]),
      .sck_i(flash_in[1]),
      .mosi_i(flash_in[0]),
      .cs_n_o(flash_cs_n),
      .sck_o(flash_sck),
      .mosi_o(flash_mosi),
      .released_o(flash_released),
      .ready_o(flash_ready),
      .closed_o(flash_closed)
   );

   // KEYCLEARB at 0 would clear the key of the FPGA; GTS and GSR at 1 would release or reset everything.
   STARTUPE2 #(
      .PROG_USR("FALSE")
   ) u_startup (
      .USRCCLKO(flash_sck),
      .USRCCLKTS(flash_released),
      .EOS(eos),
      .CLK(1'b0),
      .GSR(1'b0),
      .GTS(1'b0),
      .KEYCLEARB(1'b1),
      .PACK(1'b0),
      .USRDONEO(1'b1),
      .USRDONETS(1'b1),
      .CFGCLK(),
      .CFGMCLK(),
      .PREQ()
   );

   input_sync u_eos_sync (
      .clk(clk),
      .pin_i(eos),
      .level_o(eos_level)
   );

   OBUFT u_obuft_cs (
      .O(flash_cs_n_o),
      .I(flash_cs_n),
      .T(flash_released)
   );

   OBUFT u_obuft_mosi (
      .O(flash_mosi_o),
      .I(flash_mosi),
      .T(flash_released)
   );

   OBUFT u_obuft_wp (
      .O(flash_wp_n_o),
      .I(1'b0),
      .T(flash_released)
   );

   OBUFT u_obuft_hold (
      .O(flash_hold_n_o),
      .I(1'b1),
      .T(flash_released)
   );

   IBUF u_ibuf_miso (
      .O(flash_miso),
      .I(flash_miso_i)
   );

   always_comb begin : p_miso
      ui_flash = ui;
      if (flash_on) begin
         ui_flash[acorn_pkg::FLASH_SO] = flash_miso;
      end
   end

   assign ui_in = {ui_flash, mosi, sck, cs_n};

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

   // Layout: acorn.py reads the fields in this order, from bit 0. Those above CLK_DIV are 0 in a bitstream without the
   // flash: on, ready, closed after a wrong order, FPGA started, and a 1 that says that the flash is there.
   assign status = {1'b0, 1'b1, eos_level, flash_closed, flash_ready, flash_on, acorn_pkg::DIV_W'(CLK_DIV),
                    ctrl[acorn_pkg::C_FLASH-1:0], stamp, edges, pad_level, uo_out, uio_oe, uio_in, run,
                    acorn_pkg::MAGIC};

   assign led_o = {uo_out[2], !cs_n, run, now[BEAT_BIT]};

endmodule
