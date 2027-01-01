// ----------------------------------------------------------------------------
// Module    : lu_tx
// Purpose   : transmitter of a line unit: buffer, bit timer, words into bits (spec, section 9).
// Interface : txd_we_i queues wdata_i together with txc_i. raise_txe_o, lost_word_o and underrun_o are combinational,
//             high in the clock of the event. All outputs to the eFPGA depend only on registers and configuration.
// Latency   : a queued word starts shifting one clock after load, at the next bit boundary if txsync_i is set.
// ----------------------------------------------------------------------------
module lu_tx (
   input  logic              clk,
   input  logic              rst_n,
   input  logic              txd_we_i,
   input  logic [15:0]       wdata_i,
   input  quartet_pkg::txc_t txc_i,
   input  logic              txen_i,
   input  logic              msb_i,
   input  logic              align_i,
   input  logic              txsync_i,
   input  logic [11:0]       div_i,
   input  logic              div_we_i,
   input  logic [11:0]       mid_i,
   input  logic [11:0]       cnt_rx_clk_i,         // rc, shared when TXSYNC is 1
   input  logic              rx_end_i,
   input  logic              restart_i,
   input  logic              tx_stall_i,
   input  logic [15:0]       crc_half_i,           // unreversed CRC half using this clock's CRC bit
   output logic              tx_bit_o,
   output logic              tx_end_o,
   output logic              tx_half_o,
   output logic              tx_act_o,
   output logic [3:0]        tag_o,
   output logic              tfull_o,
   output logic              tctl_half_o,          // half field of the buffered TXC, for lu_crc
   output logic              raise_txe_o,
   output logic              lost_word_o,
   output logic              underrun_o
);

   localparam int unsigned WORD_W  = quartet_pkg::WORD_W;
   localparam int unsigned DIV_W   = 12;
   localparam int unsigned CNT_W   = 4;
   localparam int unsigned TAG_W   = 4;
   localparam logic [CNT_W-1:0] CRC_MSB_POS = CNT_W'(WORD_W - 1);

   // Buffer registers (tbuf, tctl, tfull)
   logic [WORD_W-1:0] tbuf_q, tbuf_next;
   quartet_pkg::txc_t tctl_q, tctl_next;
   logic              tfull_q, tfull_next;

   // Active transmission registers (tact, tsh, tpos, tcnt, tmore, tag, tc)
   logic              tact_q, tact_next;
   logic [WORD_W-1:0] tsh_q, tsh_next;
   logic [CNT_W-1:0]  tpos_q, tpos_next;           // index of current bit in tsh_q
   logic              tflip_q, tflip_next;         // 1 when a CRC word was loaded with MSB = 0 (mirrors tpos)
   logic [CNT_W-1:0]  cnt_tx_bit_q, cnt_tx_bit_next; // bits left after the current one (tcnt)
   logic              tmore_q, tmore_next;
   logic [TAG_W-1:0]  tag_q, tag_next;
   logic [DIV_W-1:0]  cnt_tx_clk_q, cnt_tx_clk_next; // clocks spent in current bit (tc)

   logic [DIV_W-1:0]  cnt_tx_clk_inc, tx_clk_sel;
   logic              tx_clk_end, tx_end, tx_half;
   logic              flush, tx_clear, can_load, load;
   logic              tx_step, tx_bit_done, tpos_down;
   logic [CNT_W-1:0]  tctl_bits;
   logic [TAG_W-1:0]  tctl_tag, txc_tag;
   logic              tctl_crc, tctl_more;

   assign tctl_bits      = tctl_q.bits;
   assign tctl_tag       = tctl_q.tag;
   assign tctl_crc       = tctl_q.crc;
   assign tctl_more      = tctl_q.more;
   assign txc_tag        = txc_i.tag;

   // Comparing (tc + 1) == DIV wraps identically to tc == (DIV - 1) and avoids a separate DIV - 1 subtractor.
   assign cnt_tx_clk_inc = cnt_tx_clk_q + DIV_W'(1);
   assign tx_clk_end     = (cnt_tx_clk_inc == div_i);
   assign tx_end         = tact_q && (txsync_i ? rx_end_i : tx_clk_end);
   assign tx_clk_sel     = txsync_i ? cnt_rx_clk_i : cnt_tx_clk_q;
   assign tx_half        = (tx_clk_sel < mid_i);
   assign flush          = restart_i && align_i;
   assign tx_clear       = !txen_i || flush;
   assign can_load       = tact_q ? (tx_end && !tx_stall_i && (cnt_tx_bit_q == '0)) : (!txsync_i || rx_end_i);
   assign load           = txen_i && tfull_q && !flush && can_load;
   assign tx_step        = !tx_clear && !load && tact_q;
   assign tx_bit_done    = tx_step && tx_end && !tx_stall_i;
   // CRC words always shift from v[31] down to v[0]; XOR with tflip_q preserves exact behavior if MSB changes mid-word.
   assign tpos_down      = msb_i ^ tflip_q;

   // Control path: state, counters, flags and error pulses.
   always_comb begin : p_ctrl_next
      tact_next       = tact_q;
      tfull_next      = tfull_q;
      tmore_next      = tmore_q;
      tflip_next      = tflip_q;
      cnt_tx_bit_next = cnt_tx_bit_q;
      tpos_next       = tpos_q;
      // cnt_tx_clk_q is always 0 when idle, so clearing outside active mid-bit clocks removes 12 hold multiplexers.
      cnt_tx_clk_next = (tx_step && !tx_end && !div_we_i) ? cnt_tx_clk_inc : '0;

      if (tx_clear) begin
         tact_next  = 1'b0;
         tfull_next = 1'b0;
      end else if (load) begin
         tact_next       = 1'b1;
         tfull_next      = 1'b0;
         cnt_tx_bit_next = tctl_bits;
         tpos_next       = tctl_crc ? CRC_MSB_POS : (msb_i ? tctl_bits : '0);
         tflip_next      = tctl_crc && !msb_i;
         tmore_next      = tctl_more;
      end else if (tx_bit_done) begin
         if (cnt_tx_bit_q == '0) begin
            tact_next = 1'b0;
         end else begin
            cnt_tx_bit_next = cnt_tx_bit_q - CNT_W'(1);
            tpos_next       = tpos_down ? (tpos_q - CNT_W'(1)) : (tpos_q + CNT_W'(1));
         end
      end

      // A write to TXD runs after the transmit step above, so it may refill a buffer freed in the same clock.
      if (txd_we_i && txen_i) begin
         tfull_next = 1'b1;
      end
   end

   // Data path: transmit buffer, active word and tag register.
   always_comb begin : p_data_next
      tsh_next  = tsh_q;
      tag_next  = tag_q;
      tbuf_next = tbuf_q;
      tctl_next = tctl_q;

      if (load) begin
         tsh_next = tctl_crc ? crc_half_i : tbuf_q;
         tag_next = tctl_tag;
      end
      if (!tact_q && !load) begin
         tag_next = txc_tag;
      end
      if (txd_we_i && txen_i) begin
         tbuf_next = wdata_i;
         tctl_next = txc_i;
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         tbuf_q       <= '0;
         tctl_q       <= '0;
         tfull_q      <= 1'b0;
         tact_q       <= 1'b0;
         tsh_q        <= '0;
         tpos_q       <= '0;
         tflip_q      <= 1'b0;
         cnt_tx_bit_q <= '0;
         tmore_q      <= 1'b0;
         tag_q        <= '0;
         cnt_tx_clk_q <= '0;
      end else begin
         tbuf_q       <= tbuf_next;
         tctl_q       <= tctl_next;
         tfull_q      <= tfull_next;
         tact_q       <= tact_next;
         tsh_q        <= tsh_next;
         tpos_q       <= tpos_next;
         tflip_q      <= tflip_next;
         cnt_tx_bit_q <= cnt_tx_bit_next;
         tmore_q      <= tmore_next;
         tag_q        <= tag_next;
         cnt_tx_clk_q <= cnt_tx_clk_next;
      end
   end

   assign tx_bit_o    = tsh_q[tpos_q];
   assign tx_end_o    = tx_end;
   assign tx_half_o   = tx_half;
   assign tx_act_o    = tact_q;
   assign tag_o       = tag_q;
   assign tfull_o     = tfull_q;
   assign tctl_half_o = tctl_q.half;
   assign raise_txe_o = (tx_clear && tfull_q) || load;
   assign underrun_o  = tx_bit_done && (cnt_tx_bit_q == '0) && tmore_q;
   assign lost_word_o = txd_we_i && (!txen_i || (tfull_q && !load && !flush));

endmodule
