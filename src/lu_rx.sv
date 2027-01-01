// ----------------------------------------------------------------------------
// Module    : lu_rx
// Purpose   : receive bit timer, start-pattern hunter and deserializer of a line unit (spec, section 9).
// Interface : rx_bit_i and rx_valid_i shift bits into rsh_o; rx_cut_i ends a non-empty word early. rxd_read_i clears
//             rfull_o when no new word completes in the same clock. raise_rxf_o and overrun_o are combinational.
// Latency   : a completed word appears in rxd_o on the next clock. All outputs to the eFPGA come from registers and
//             configuration, so no combinational loop passes through the eFPGA.
// ----------------------------------------------------------------------------
module lu_rx (
   input  logic        clk,
   input  logic        rst_n,
   input  logic        rxen_i,
   input  logic        msb_i,
   input  logic        hunt_cfg_i,
   input  logic        align_i,
   input  logic [3:0]  rxnb_i,
   input  logic [11:0] div_i,
   input  logic        div_we_i,
   input  logic [11:0] mid_i,
   input  logic [7:0]  sync_i,
   input  logic        restart_i,
   input  logic        rx_bit_i,
   input  logic        rx_valid_i,
   input  logic        rx_cut_i,
   input  logic        rxd_read_i,
   output logic [11:0] cnt_rx_clk_o,               // rc
   output logic        rx_mid_o,
   output logic        rx_end_o,
   output logic        rx_hunt_o,
   output logic        rx_last_o,
   output logic [15:0] rsh_o,
   output logic [3:0]  cnt_rx_bit_o,               // rcnt
   output logic [15:0] rxd_o,
   output logic [3:0]  rlen_o,
   output logic        rfull_o,
   output logic        raise_rxf_o,
   output logic        overrun_o
);

   localparam int unsigned WORD_W    = quartet_pkg::WORD_W;
   localparam int unsigned DIV_W     = 12;
   localparam int unsigned CNT_W     = 4;
   localparam int unsigned SYNC_W    = 8;
   localparam logic [CNT_W-1:0] SYNC_LAST = CNT_W'(SYNC_W - 1);

   logic [DIV_W-1:0]  cnt_rx_clk_q, cnt_rx_clk_next; // clocks since the start of the received bit (rc)
   logic              ron_q, ron_next;               // RXEN delayed by one clock so hunt loads HUNT on enable
   logic              hunt_q, hunt_next;
   logic [WORD_W-1:0] rsh_q, rsh_next;
   logic [CNT_W-1:0]  cnt_rx_bit_q, cnt_rx_bit_next; // bits accumulated in current word or hunt window (rcnt)
   logic [CNT_W-1:0]  rnb_q, rnb_next;               // bits minus one captured at the start of the word
   logic [WORD_W-1:0] rxd_q, rxd_next;
   logic [CNT_W-1:0]  rlen_q, rlen_next;
   logic              rfull_q, rfull_next;

   logic [DIV_W-1:0]  cnt_rx_clk_inc;
   logic [CNT_W-1:0]  size, rlen_done;
   logic              rx_end, rx_mid, rx_last;
   logic              flush, rx_clear, rsh_we, rx_has_bits, done, sync_match;
   logic [SYNC_W-1:0] sync_rev, sync_target, hunt_window;
   logic [WORD_W-1:0] rsh_shift_left, rxd_masked;

   // Comparing (rc + 1) == DIV wraps identically to rc == (DIV - 1) and avoids a separate DIV - 1 subtractor.
   assign cnt_rx_clk_inc = cnt_rx_clk_q + DIV_W'(1);
   assign rx_end         = (cnt_rx_clk_inc == div_i);
   assign rx_mid         = (cnt_rx_clk_q == mid_i);
   assign size           = (cnt_rx_bit_q == '0) ? rxnb_i : rnb_q;
   assign rx_last        = !hunt_q && (cnt_rx_bit_q == size);
   assign flush          = restart_i && align_i;
   assign rx_clear       = !ron_q || flush;
   assign rsh_we         = rx_valid_i && !rx_clear;
   assign rx_has_bits    = rx_valid_i || (cnt_rx_bit_q != '0);
   assign done           = !rx_clear && !hunt_q && ((rx_valid_i && (cnt_rx_bit_q == size)) ||
                                                  (rx_cut_i && rx_has_bits));
   // When done is high, the completed word has n = rcnt + rx_valid bits (1..16), so n - 1 fits in 4 bits.
   assign rlen_done      = rx_valid_i ? cnt_rx_bit_q : (cnt_rx_bit_q - CNT_W'(1));
   assign rsh_shift_left = {rsh_q[WORD_W-2:0], rx_bit_i};
   assign hunt_window    = {rsh_q[SYNC_W-2:0], rx_bit_i};

   // Hunt always shifts left, so LSB-first SYNC (bit 0 first) matches its bit-reversed image in the low 8 bits.
   for (genvar i = 0; i < SYNC_W; i++) begin : g_sync_rev
      assign sync_rev[i] = sync_i[SYNC_W - 1 - i];
   end

   assign sync_target = msb_i ? sync_i : sync_rev;
   assign sync_match  = (hunt_window == sync_target);

   // Data path: shift register insertion and zero-padded word capture.
   always_comb begin : p_data_next
      rsh_next = rsh_q;
      if (rsh_we) begin
         if (msb_i || hunt_q) begin
            rsh_next = rsh_shift_left;
         end else begin
            rsh_next[cnt_rx_bit_q] = rx_bit_i;
         end
      end

      rxd_next = done ? rxd_masked : rxd_q;
   end

   assign rxd_masked[0] = rsh_next[0];
   for (genvar i = 1; i < WORD_W; i++) begin : g_rxd_mask
      assign rxd_masked[i] = (rlen_done >= CNT_W'(i)) ? rsh_next[i] : 1'b0;
   end

   // Control path: bit timer, hunt state, bit counters and full flag.
   always_comb begin : p_ctrl_next
      cnt_rx_clk_next = (restart_i || rx_end || div_we_i) ? '0 : cnt_rx_clk_inc;
      ron_next        = rxen_i;
      hunt_next       = hunt_q;
      cnt_rx_bit_next = cnt_rx_bit_q;
      rnb_next        = rnb_q;
      rlen_next       = rlen_q;
      rfull_next      = rfull_q;

      if (rx_clear) begin
         hunt_next       = hunt_cfg_i;
         cnt_rx_bit_next = '0;
      end else if (hunt_q) begin
         if (rx_valid_i) begin
            if (cnt_rx_bit_q < SYNC_LAST) begin
               cnt_rx_bit_next = cnt_rx_bit_q + CNT_W'(1);
            end else if (sync_match) begin
               hunt_next       = 1'b0;
               cnt_rx_bit_next = '0;
            end
         end
      end else begin
         if (cnt_rx_bit_q == '0) begin
            rnb_next = rxnb_i;
         end
         if (done) begin
            rlen_next       = rlen_done;
            cnt_rx_bit_next = '0;
         end else if (rx_valid_i) begin
            cnt_rx_bit_next = cnt_rx_bit_q + CNT_W'(1);
         end
      end

      if (done) begin
         rfull_next = 1'b1;
      end else if (rxd_read_i) begin
         rfull_next = 1'b0;
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         cnt_rx_clk_q <= '0;
         ron_q        <= 1'b0;
         hunt_q       <= 1'b0;
         rsh_q        <= '0;
         cnt_rx_bit_q <= '0;
         rnb_q        <= '0;
         rxd_q        <= '0;
         rlen_q       <= '0;
         rfull_q      <= 1'b0;
      end else begin
         cnt_rx_clk_q <= cnt_rx_clk_next;
         ron_q        <= ron_next;
         hunt_q       <= hunt_next;
         rsh_q        <= rsh_next;
         cnt_rx_bit_q <= cnt_rx_bit_next;
         rnb_q        <= rnb_next;
         rxd_q        <= rxd_next;
         rlen_q       <= rlen_next;
         rfull_q      <= rfull_next;
      end
   end

   assign cnt_rx_clk_o = cnt_rx_clk_q;
   assign rx_mid_o     = rx_mid;
   assign rx_end_o     = rx_end;
   assign rx_hunt_o    = hunt_q;
   assign rx_last_o    = rx_last;
   assign rsh_o        = rsh_q;
   assign cnt_rx_bit_o = cnt_rx_bit_q;
   assign rxd_o        = rxd_q;
   assign rlen_o       = rlen_q;
   assign rfull_o      = rfull_q;
   assign raise_rxf_o  = done;
   assign overrun_o    = done && rfull_q && !rxd_read_i;

endmodule
