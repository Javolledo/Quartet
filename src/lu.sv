// ----------------------------------------------------------------------------
// Module    : lu
// Purpose   : line unit: turns words into bits and bits into words, through its eFPGA (spec, section 9).
// Interface : registers behind we_i, re_i, addr_i, wdata_i, rdata_o. raise_o and the errors are high in the clock of
//             the event.
// Latency   : rdata_o answers in the same clock as addr_i. A write counts from the next clock, except the
//             configuration of the eFPGA.
// ----------------------------------------------------------------------------
module lu #(
   parameter int unsigned N_LUT = 16,
   parameter int unsigned N_CFG = 39               // configuration words of the eFPGA
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      we_i,
   input  logic                      re_i,         // read by the host or by a thread of the group of the unit
   input  logic [7:0]                addr_i,
   input  logic [15:0]               wdata_i,
   output logic [15:0]               rdata_o,
   input  logic [15:0]               time_i,       // TIME[15:0]
   input  logic [quartet_pkg::N_IN-1:0] pin_i,     // after the synchroniser
   input  logic [1:0]                other_line_i, // lines 3 and 2 of the other line unit, one clock late
   output logic [quartet_pkg::N_LINE-1:0] line_o,  // straight from the eFPGA, for the pin matrix
   output logic [1:0]                line_late_o,  // lines 3 and 2, one clock late
   output logic [3:0]                raise_o,      // EV1, EV0, RXF, TXE
   output logic                      rxd_read_o,   // re_i of RXD
   output logic                      overrun_o,    // a word was received before RXD was read
   output logic                      lost_word_o,  // a word was written that could not be taken
   output logic                      underrun_o    // no next word after one with MORE
);

   localparam int unsigned WORD_W       = quartet_pkg::WORD_W;
   localparam int unsigned DIV_W        = 12;
   localparam int unsigned SYNC_W       = 8;
   localparam int unsigned CRC_W        = 32;
   localparam int unsigned CNT_W        = 4;
   localparam int unsigned TAG_W        = 4;
   localparam int unsigned PSEL_W       = 4;
   localparam int unsigned N_FAB_PIN    = 4;
   localparam int unsigned LINE_LATE_LO = 2;
   localparam int unsigned LINE_LATE_HI = 3;
   localparam logic [1:0]  STAT_PAD     = 2'b00;

   // Configuration and control from lu_regs
   quartet_pkg::lu_ctrl_t ctrl;
   quartet_pkg::txc_t     txc;
   logic [DIV_W-1:0]      div_cfg, mid;
   logic [SYNC_W-1:0]     sync_pat;
   logic [WORD_W-1:0]     psel;
   logic [CRC_W-1:0]      poly, seed;
   logic                  txd_we, crcl_we, rxd_read, cfg_lost_word, div_we;
   logic [N_CFG-1:0]      fab_cfg_we;
   logic [WORD_W-1:0]     cfg_data;

   // Transmitter signals
   logic                  tx_bit, tx_end, tx_half, tx_act;
   logic [TAG_W-1:0]      tx_tag;
   logic                  tfull, tctl_half, raise_txe, tx_lost_word;

   // Receiver signals
   logic [DIV_W-1:0]      cnt_rx_clk;
   logic                  rx_mid, rx_end, rx_hunt, rx_last;
   logic [WORD_W-1:0]     rsh, rxd;
   logic [CNT_W-1:0]      cnt_rx_bit, rlen;
   logic                  rfull, raise_rxf;

   // CRC signals
   logic                  crc_load_seed, crc_msb;
   logic [CRC_W-1:0]      crc;
   logic [WORD_W-1:0]     crc_half;

   // Fabric interface and event / delayed-line registers
   logic [WORD_W-1:0]     pin_pool;
   logic [N_FAB_PIN-1:0]  fab_pin;
   quartet_pkg::fab_in_t  fab_in;
   quartet_pkg::fab_out_t fab_out;
   logic [1:0]            ev_prev_q, ev_rise;
   logic [WORD_W-1:0]     cap_q, cap_next;
   logic [1:0]            line_late_q;
   logic [WORD_W-1:0]     stat;

   // Unpacked plain wires for sub-module connections (coding rule D-05)
   logic                  ctrl_txen, ctrl_rxen, ctrl_msb, ctrl_hunt;
   logic                  ctrl_crcinv, ctrl_align, ctrl_faben, ctrl_txsync;
   logic [CNT_W-1:0]      ctrl_rxnb;
   logic                  fab_restart, fab_tx_stall, fab_rx_bit, fab_rx_valid;
   logic                  fab_rx_cut, fab_crc_valid, fab_crc_bit;

   assign ctrl_txen   = ctrl.txen;
   assign ctrl_rxen   = ctrl.rxen;
   assign ctrl_msb    = ctrl.msb;
   assign ctrl_hunt   = ctrl.hunt;
   assign ctrl_crcinv = ctrl.crcinv;
   assign ctrl_align  = ctrl.align;
   assign ctrl_faben  = ctrl.faben;
   assign ctrl_txsync = ctrl.txsync;
   assign ctrl_rxnb   = ctrl.rxnb;

   assign fab_restart   = fab_out.restart;
   assign fab_tx_stall  = fab_out.tx_stall;
   assign fab_rx_bit    = fab_out.rx_bit;
   assign fab_rx_valid  = fab_out.rx_valid;
   assign fab_rx_cut    = fab_out.rx_cut;
   assign fab_crc_valid = fab_out.crc_valid;
   assign fab_crc_bit   = fab_out.crc_bit;

   assign crc_load_seed = crcl_we || (ctrl.crcsync && rx_hunt && !tx_act);
   assign ev_rise       = fab_out.ev & ~ev_prev_q;
   assign cap_next      = ev_rise[0] ? time_i : cap_q;
   assign stat          = {rlen, cnt_rx_bit, STAT_PAD, fab_out.ev, rfull, rx_hunt, tfull, tx_act};

   // Input pin selector for the four eFPGA pins: 0..12 input pins, 13..14 other unit lines 2 and 3, 15 zero.
   assign pin_pool = {1'b0, other_line_i, pin_i};

   for (genvar i = 0; i < N_FAB_PIN; i++) begin : g_fab_pin
      assign fab_pin[i] = pin_pool[psel[PSEL_W * i +: PSEL_W]];
   end

   always_comb begin : p_fab_in
      fab_in         = '0;
      fab_in.pin     = fab_pin;
      fab_in.tx_bit  = tx_bit;
      fab_in.tx_end  = tx_end;
      fab_in.tx_half = tx_half;
      fab_in.tx_act  = tx_act;
      fab_in.rx_mid  = rx_mid;
      fab_in.rx_end  = rx_end;
      fab_in.crc_msb = crc_msb;
      fab_in.rx_hunt = rx_hunt;
      fab_in.rx_last = rx_last;
      fab_in.tag     = tx_tag;
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         ev_prev_q   <= '0;
         cap_q       <= '0;
         line_late_q <= '0;
      end else begin
         ev_prev_q   <= fab_out.ev;
         cap_q       <= cap_next;
         line_late_q <= fab_out.line[LINE_LATE_HI:LINE_LATE_LO];
      end
   end

   lu_regs #(
      .N_CFG(N_CFG)
   ) u_regs (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_i),
      .re_i(re_i),
      .addr_i(addr_i),
      .wdata_i(wdata_i),
      .rdata_o(rdata_o),
      .rxd_i(rxd),
      .rsh_i(rsh),
      .stat_i(stat),
      .cap_i(cap_q),
      .crc_i(crc),
      .txd_we_o(txd_we),
      .crcl_we_o(crcl_we),
      .div_we_o(div_we),
      .rxd_read_o(rxd_read),
      .cfg_lost_word_o(cfg_lost_word),
      .ctrl_o(ctrl),
      .txc_o(txc),
      .div_o(div_cfg),
      .mid_o(mid),
      .sync_o(sync_pat),
      .psel_o(psel),
      .poly_o(poly),
      .seed_o(seed),
      .fab_cfg_we_o(fab_cfg_we),
      .cfg_data_o(cfg_data)
   );

   lu_tx u_tx (
      .clk(clk),
      .rst_n(rst_n),
      .txd_we_i(txd_we),
      .wdata_i(wdata_i),
      .txc_i(txc),
      .txen_i(ctrl_txen),
      .msb_i(ctrl_msb),
      .align_i(ctrl_align),
      .txsync_i(ctrl_txsync),
      .div_i(div_cfg),
      .div_we_i(div_we),
      .mid_i(mid),
      .cnt_rx_clk_i(cnt_rx_clk),
      .rx_end_i(rx_end),
      .restart_i(fab_restart),
      .tx_stall_i(fab_tx_stall),
      .crc_half_i(crc_half),
      .tx_bit_o(tx_bit),
      .tx_end_o(tx_end),
      .tx_half_o(tx_half),
      .tx_act_o(tx_act),
      .tag_o(tx_tag),
      .tfull_o(tfull),
      .tctl_half_o(tctl_half),
      .raise_txe_o(raise_txe),
      .lost_word_o(tx_lost_word),
      .underrun_o(underrun_o)
   );

   lu_rx u_rx (
      .clk(clk),
      .rst_n(rst_n),
      .rxen_i(ctrl_rxen),
      .msb_i(ctrl_msb),
      .hunt_cfg_i(ctrl_hunt),
      .align_i(ctrl_align),
      .rxnb_i(ctrl_rxnb),
      .div_i(div_cfg),
      .div_we_i(div_we),
      .mid_i(mid),
      .sync_i(sync_pat),
      .restart_i(fab_restart),
      .rx_bit_i(fab_rx_bit),
      .rx_valid_i(fab_rx_valid),
      .rx_cut_i(fab_rx_cut),
      .rxd_read_i(rxd_read),
      .cnt_rx_clk_o(cnt_rx_clk),
      .rx_mid_o(rx_mid),
      .rx_end_o(rx_end),
      .rx_hunt_o(rx_hunt),
      .rx_last_o(rx_last),
      .rsh_o(rsh),
      .cnt_rx_bit_o(cnt_rx_bit),
      .rxd_o(rxd),
      .rlen_o(rlen),
      .rfull_o(rfull),
      .raise_rxf_o(raise_rxf),
      .overrun_o(overrun_o)
   );

   lu_crc u_crc (
      .clk(clk),
      .rst_n(rst_n),
      .load_seed_i(crc_load_seed),
      .crc_valid_i(fab_crc_valid),
      .crc_bit_i(fab_crc_bit),
      .poly_i(poly),
      .seed_i(seed),
      .crcinv_i(ctrl_crcinv),
      .half_i(tctl_half),
      .crc_o(crc),
      .crc_msb_o(crc_msb),
      .crc_half_o(crc_half)
   );

   lu_fabric #(
      .N_LUT(N_LUT),
      .N_CFG(N_CFG)
   ) u_fabric (
      .clk(clk),
      .rst_n(rst_n),
      .en_i(ctrl_faben),
      .in_i(fab_in),
      .out_o(fab_out),
      .cfg_we_i(fab_cfg_we),
      .cfg_data_i(cfg_data)
   );

   assign line_o                         = fab_out.line;
   assign line_late_o                    = line_late_q;
   assign raise_o[quartet_pkg::FLAG_TXE] = raise_txe;
   assign raise_o[quartet_pkg::FLAG_RXF] = raise_rxf;
   assign raise_o[quartet_pkg::FLAG_EV0] = ev_rise[0];
   assign raise_o[quartet_pkg::FLAG_EV1] = ev_rise[1];
   assign rxd_read_o                     = rxd_read;
   assign lost_word_o                    = tx_lost_word || cfg_lost_word;

endmodule
