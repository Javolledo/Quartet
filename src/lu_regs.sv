// ----------------------------------------------------------------------------
// Module    : lu_regs
// Purpose   : registers of a line unit, with the configuration of its eFPGA (spec, section 9).
// Interface : we_i writes at the end of the clock. rdata_o answers addr_i in the same clock without depending on re_i.
//             Configuration words share one data flip-flop and one strobe flip-flop each, so a write in the clock right
//             after another configuration write is dropped and asserts cfg_lost_word_o.
// Latency   : rdata_o, none. Register and configuration writes count from the next clock.
// ----------------------------------------------------------------------------
module lu_regs #(
   parameter int unsigned N_CFG = 39               // configuration words of the eFPGA
) (
   input  logic                  clk,
   input  logic                  rst_n,
   input  logic                  we_i,
   input  logic                  re_i,
   input  logic [7:0]            addr_i,
   input  logic [15:0]           wdata_i,
   output logic [15:0]           rdata_o,
   // readback state from the datapath
   input  logic [15:0]           rxd_i,
   input  logic [15:0]           rsh_i,
   input  logic [15:0]           stat_i,
   input  logic [15:0]           cap_i,
   input  logic [31:0]           crc_i,
   // decoded bus strobes
   output logic                  txd_we_o,
   output logic                  crcl_we_o,
   output logic                  div_we_o,         // a write to DIV is taken: both bit timers start from 0
   output logic                  rxd_read_o,
   output logic                  cfg_lost_word_o,  // back-to-back configuration write was dropped
   // configuration and control outputs
   output quartet_pkg::lu_ctrl_t ctrl_o,
   output quartet_pkg::txc_t     txc_o,
   output logic [11:0]           div_o,
   output logic [11:0]           mid_o,
   output logic [7:0]            sync_o,
   output logic [15:0]           psel_o,
   output logic [31:0]           poly_o,
   output logic [31:0]           seed_o,
   // eFPGA configuration port, straight from flip-flops
   output logic [N_CFG-1:0]      fab_cfg_we_o,
   output logic [15:0]           cfg_data_o
);

   localparam int unsigned WORD_W    = quartet_pkg::WORD_W;
   localparam int unsigned CRC_W     = 32;
   localparam int unsigned DIV_W     = 12;
   localparam int unsigned SYNC_W    = 8;
   localparam int unsigned ADDR_W    = 8;
   localparam int unsigned CTRL_W    = 13;
   localparam int unsigned TXC_W     = 11;
   localparam int unsigned CFG_IDX_W = (N_CFG > 1) ? $clog2(N_CFG) : 1;

   quartet_pkg::lu_ctrl_t ctrl_q, ctrl_next;
   quartet_pkg::txc_t     txc_q, txc_next;

   // These go through the eFPGA to the pins in the clock after the write: a latch, which opens late, would not arrive.
   logic [DIV_W-1:0]      div_q, div_next;
   logic [DIV_W-1:0]      mid_q, mid_next;
   logic [WORD_W-1:0]     psel_q, psel_next;

   // One shared data register and one strobe per configuration word, so cfg_word latches see stable data while closing.
   logic [WORD_W-1:0]     cfg_data_q, cfg_data_next;
   logic                  cfg_busy_q, cfg_busy_next;
   logic                  we_sync_q, we_sync_next;
   logic                  we_polyl_q, we_polyl_next;
   logic                  we_polyh_q, we_polyh_next;
   logic                  we_seedl_q, we_seedl_next;
   logic                  we_seedh_q, we_seedh_next;
   logic [N_CFG-1:0]      fab_cfg_we_q, fab_cfg_we_next;

   logic [ADDR_W-1:0]     fab_cfg_off;
   logic [CFG_IDX_W-1:0]  fab_cfg_idx;
   logic                  is_reg_cfg, is_fab_cfg, is_cfg_addr, cfg_accept;
   logic                  we_div, we_mid, we_psel;

   logic [DIV_W-1:0]      wdata_div;
   logic [SYNC_W-1:0]     cfg_data_sync;
   logic [WORD_W-1:0]     polyl_word, polyh_word, seedl_word, seedh_word;
   logic [CTRL_W-1:0]     wdata_ctrl;
   logic [TXC_W-1:0]      wdata_txc;
   logic [WORD_W-1:0]     crc_lo, crc_hi;

   assign fab_cfg_off   = addr_i - quartet_pkg::LU_CFG;
   assign fab_cfg_idx   = fab_cfg_off[CFG_IDX_W-1:0];
   assign is_fab_cfg    = (addr_i >= quartet_pkg::LU_CFG) && (fab_cfg_off < ADDR_W'(N_CFG));
   assign cfg_data_sync = cfg_data_q[SYNC_W-1:0];
   assign wdata_div     = wdata_i[DIV_W-1:0];
   assign wdata_ctrl    = wdata_i[CTRL_W-1:0];
   assign wdata_txc     = wdata_i[TXC_W-1:0];
   assign crc_lo        = crc_i[WORD_W-1:0];
   assign crc_hi        = crc_i[CRC_W-1:WORD_W];

   assign txd_we_o        = we_i && (addr_i == quartet_pkg::LU_TXD);
   assign crcl_we_o       = we_i && (addr_i == quartet_pkg::LU_CRCL);
   assign div_we_o        = we_div;
   assign rxd_read_o      = re_i && (addr_i == quartet_pkg::LU_RXD);
   assign is_cfg_addr     = is_reg_cfg || is_fab_cfg;
   assign cfg_accept      = we_i && is_cfg_addr && !cfg_busy_q;
   assign cfg_lost_word_o = we_i && is_cfg_addr && cfg_busy_q;

   // Control path: write decode and configuration write timing.
   always_comb begin : p_ctrl_next
      is_reg_cfg      = 1'b0;
      we_div          = 1'b0;
      we_mid          = 1'b0;
      we_sync_next    = 1'b0;
      we_psel         = 1'b0;
      we_polyl_next   = 1'b0;
      we_polyh_next   = 1'b0;
      we_seedl_next   = 1'b0;
      we_seedh_next   = 1'b0;
      fab_cfg_we_next = '0;

      case (addr_i)
         quartet_pkg::LU_DIV: begin
            is_reg_cfg = 1'b1;
            we_div     = cfg_accept;
         end
         quartet_pkg::LU_MID: begin
            is_reg_cfg = 1'b1;
            we_mid     = cfg_accept;
         end
         quartet_pkg::LU_SYNC: begin
            is_reg_cfg   = 1'b1;
            we_sync_next = cfg_accept;
         end
         quartet_pkg::LU_PSEL: begin
            is_reg_cfg = 1'b1;
            we_psel    = cfg_accept;
         end
         quartet_pkg::LU_POLYL: begin
            is_reg_cfg    = 1'b1;
            we_polyl_next = cfg_accept;
         end
         quartet_pkg::LU_POLYH: begin
            is_reg_cfg    = 1'b1;
            we_polyh_next = cfg_accept;
         end
         quartet_pkg::LU_SEEDL: begin
            is_reg_cfg    = 1'b1;
            we_seedl_next = cfg_accept;
         end
         quartet_pkg::LU_SEEDH: begin
            is_reg_cfg    = 1'b1;
            we_seedh_next = cfg_accept;
         end
         default: begin
            is_reg_cfg = 1'b0;
         end
      endcase

      if (cfg_accept && is_fab_cfg) begin
         fab_cfg_we_next[fab_cfg_idx] = 1'b1;
      end

      cfg_busy_next = cfg_accept;
   end

   // Data path: register values and read multiplexer.
   always_comb begin : p_data_next
      ctrl_next     = ctrl_q;
      txc_next      = txc_q;
      cfg_data_next = cfg_data_q;
      div_next      = div_q;
      mid_next      = mid_q;
      psel_next     = psel_q;

      if (we_i && (addr_i == quartet_pkg::LU_CTRL)) begin
         ctrl_next = wdata_ctrl;
      end
      if (we_i && (addr_i == quartet_pkg::LU_TXC)) begin
         txc_next = wdata_txc;
      end
      if (cfg_accept) begin
         cfg_data_next = wdata_i;
      end
      if (we_div) begin
         div_next = wdata_div;
      end
      if (we_mid) begin
         mid_next = wdata_div;
      end
      if (we_psel) begin
         psel_next = wdata_i;
      end
   end

   always_comb begin : p_rdata
      rdata_o = '0;
      case (addr_i)
         quartet_pkg::LU_RXD: begin
            rdata_o = rxd_i;
         end
         quartet_pkg::LU_RXS: begin
            rdata_o = rsh_i;
         end
         quartet_pkg::LU_STAT: begin
            rdata_o = stat_i;
         end
         quartet_pkg::LU_CAP: begin
            rdata_o = cap_i;
         end
         quartet_pkg::LU_CRCL: begin
            rdata_o = crc_lo;
         end
         quartet_pkg::LU_CRCH: begin
            rdata_o = crc_hi;
         end
         default: begin
            rdata_o = '0;
         end
      endcase
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         ctrl_q       <= '0;
         txc_q        <= '0;
         cfg_data_q   <= '0;
         cfg_busy_q   <= 1'b0;
         div_q        <= '0;
         mid_q        <= '0;
         psel_q       <= '0;
         we_sync_q    <= 1'b0;
         we_polyl_q   <= 1'b0;
         we_polyh_q   <= 1'b0;
         we_seedl_q   <= 1'b0;
         we_seedh_q   <= 1'b0;
         fab_cfg_we_q <= '0;
      end else begin
         ctrl_q       <= ctrl_next;
         txc_q        <= txc_next;
         cfg_data_q   <= cfg_data_next;
         cfg_busy_q   <= cfg_busy_next;
         div_q        <= div_next;
         mid_q        <= mid_next;
         psel_q       <= psel_next;
         we_sync_q    <= we_sync_next;
         we_polyl_q   <= we_polyl_next;
         we_polyh_q   <= we_polyh_next;
         we_seedl_q   <= we_seedl_next;
         we_seedh_q   <= we_seedh_next;
         fab_cfg_we_q <= fab_cfg_we_next;
      end
   end

   cfg_word #(
      .W(SYNC_W)
   ) u_sync (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_sync_q),
      .data_i(cfg_data_sync),
      .word_o(sync_o)
   );

   cfg_word #(
      .W(WORD_W)
   ) u_polyl (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_polyl_q),
      .data_i(cfg_data_q),
      .word_o(polyl_word)
   );

   cfg_word #(
      .W(WORD_W)
   ) u_polyh (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_polyh_q),
      .data_i(cfg_data_q),
      .word_o(polyh_word)
   );

   cfg_word #(
      .W(WORD_W)
   ) u_seedl (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_seedl_q),
      .data_i(cfg_data_q),
      .word_o(seedl_word)
   );

   cfg_word #(
      .W(WORD_W)
   ) u_seedh (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_seedh_q),
      .data_i(cfg_data_q),
      .word_o(seedh_word)
   );

   assign div_o        = div_q;
   assign mid_o        = mid_q;
   assign psel_o       = psel_q;
   assign ctrl_o       = ctrl_q;
   assign txc_o        = txc_q;
   assign poly_o       = {polyh_word, polyl_word};
   assign seed_o       = {seedh_word, seedl_word};
   assign fab_cfg_we_o = fab_cfg_we_q;
   assign cfg_data_o   = cfg_data_q;

endmodule
