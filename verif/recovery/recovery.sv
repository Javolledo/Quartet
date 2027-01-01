// ----------------------------------------------------------------------------
// What recovery.py proves: whatever value the flip-flops of a block hold, also one that it can never reach, the normal
// way to stop the block makes it forget it. Only step_q has an initial value. Every input without a value here is free.
// ----------------------------------------------------------------------------

// The host port. The select goes up for one clock, whatever was going on. Then a whole frame of 48 bits, two clocks each.
// HOST_READ = 1: reads ID. 0: writes 0 in RUN of cluster 0, the order that stops its four threads.
module recover_host #(
   parameter logic HOST_READ = 1'b1
) (
   input logic              clk,
   input logic [1:0]        gnt,
   input logic [1:0][15:0]  rdata,
   input logic [1:0]        irq, irq_err_en
);
   localparam logic [15:0] COMMAND = HOST_READ ? {1'b0, 3'd7, 12'h000} : {1'b1, 3'd0, 12'h600};
   localparam logic [15:0] WRITTEN = 16'h0000;
   localparam int          LAST    = HOST_READ ? 97 : 65;

   logic [7:0]              step_q = '0;
   logic [6:0]              half;                  // half periods of the clock of the host since the select went down
   logic [5:0]              place;                 // bit of the frame
   logic                    cs_n, sck, mosi, miso;
   quartet_pkg::bus_req_t   req;
   logic [1:0]              req_sel;
   logic                    unused_irq, unused_pin_we;
   logic [3:0]              unused_pin_addr;
   logic [15:0]             unused_pin_data;

   assign half  = 7'(step_q - 8'd1);
   assign place = half[6:1];
   assign cs_n  = (step_q == '0) || (step_q >= 8'd97);
   assign sck   = (step_q != '0) && half[0];
   assign mosi  = (place < 6'd16) ? COMMAND[4'(15 - place)] : (place < 6'd32) && WRITTEN[4'(31 - place)];

   host u_host (                                   // with two clusters: recovery.py
      .clk(clk), .rst_n(1'b1), .cs_n_i(cs_n), .sck_i(sck), .mosi_i(mosi), .miso_o(miso), .irq_o(unused_irq), .req_o(req),
      .req_sel_o(req_sel), .gnt_i(gnt), .rdata_i(rdata), .irq_i(irq), .irq_err_en_i(irq_err_en), .pin_we_o(unused_pin_we),
      .pin_addr_o(unused_pin_addr), .pin_data_o(unused_pin_data)
   );

   always_ff @(posedge clk) begin
      step_q <= (step_q == '1) ? step_q : step_q + 8'd1;
      if (HOST_READ && !cs_n && sck && (place >= 6'd32)) begin
         read_id: assert (miso == quartet_pkg::ID_VALUE[4'(47 - place)]);
      end
      // The last bit of the word is in step 64. The request has to be there in the next clock, alone, until it is served.
      if (!HOST_READ && (step_q == 8'd65)) begin
         stop_order: assert (req.valid && req.write && (req.addr == 12'h600) && (req.data == WRITTEN) && (req_sel == 2'b01));
      end
      reached: cover (step_q == 8'(LAST));
   end
endmodule

// The sequencer, with thread T halted since the first clock and running again from clock START. The others do anything.
module recover_seq #(
   parameter logic [3:0] START = 4'd4
) (
   input logic              clk,
   input logic [3:0]        run_other,
   input logic [1:0]        choice,
   input logic [15:0]       fetch_data, high_late, bus_rdata,
   input logic [12:0]       pin,
   input logic [1:0]        line3,
   input logic [7:0]        flag_seen
);
   logic [3:0]              step_q = '0;
   logic [15:0]             time_q;                // any value at the start
   (* anyconst *) logic [1:0] t;                   // the thread, any of the four
   logic [3:0]              run, one, fire, late, lost, illegal;
   logic                    on, turn, executed_q;
   logic [9:0]              fetch_addr;
   logic [3:0][9:0]         pc;
   quartet_pkg::act_now_t   act;
   quartet_pkg::bus_req_t   req;
   quartet_pkg::sig_kind_t  sig_kind;
   logic                    look, take, unused_line;
   logic [7:0]              unused_mask, unused_sig;
   logic [3:0][3:0]         unused_pin;
   logic [3:0]              unused_level, unused_enable;

   assign on   = (step_q >= START);
   assign one  = 4'd1 << t;
   assign run  = (run_other & ~one) | (on ? one : '0);
   assign turn = (time_q[1:0] == t);

   seq u_seq (
      .clk(clk), .rst_n(1'b1), .time_i(time_q), .high_late_i(high_late), .run_i(run), .fetch_addr_o(fetch_addr),
      .fetch_data_i(fetch_data), .pin_i(pin), .line3_i(line3), .act_now_o(act), .act_timed_fire_o(fire), .act_timed_pin_o(unused_pin),
      .act_timed_level_o(unused_level), .act_timed_enable_o(unused_enable), .bus_req_o(req), .bus_rdata_i(bus_rdata),
      .flag_look_o(look), .flag_line_o(unused_line), .flag_mask_o(unused_mask), .flag_seen_i(flag_seen), .flag_take_o(take),
      .sig_kind_o(sig_kind), .sig_mask_o(unused_sig), .pc_o(pc), .err_late_o(late), .err_lost_o(lost), .err_illegal_o(illegal)
   );

   always_ff @(posedge clk) begin
      step_q     <= (step_q == '1) ? step_q : step_q + 4'd1;
      time_q     <= time_q + 16'd1;
      executed_q <= (step_q != '0) && (executed_q || (on && (pc[t] != {t, 8'd0})));
      if (!on) begin
         halted_time: assert (!fire[t] && !late[t] && !lost[t] && !illegal[t]);
         halted_turn: assert (!turn || (!req.valid && (act.mask == '0) && !look && !take && (sig_kind == quartet_pkg::SIG_NONE)));
         halted_pc:   assert (pc[t] == {t, 8'd0});
      end
      // After the order to run, the first words that the thread fetches are those of its start, and nothing old is left.
      if (on && (time_q[1:0] == (t + 2'd2)) && (step_q < START + 4'd4)) begin
         first_fetch: assert (fetch_addr == {t, 8'd0});
      end
      if (on && (step_q < START + 4'd2)) begin
         nothing_old: assert (!fire[t] && !(turn && (req.valid || (act.mask != '0))));
      end
      runs_again: cover (executed_q);
   end
endmodule

// A receiver, switched off for two clocks and on again. Its first word is the first bits that arrive, no more and no less.
module recover_rx (
   input logic              clk,
   input logic              hunt_old, align, restart, rx_bit, rx_valid, rxd_read,
   input logic [11:0]       div, mid,
   input logic              div_we,
   input logic [7:0]        sync
);
   logic [5:0]              step_q = '0;
   logic [4:0]              count;               // bits since it is on
   (* anyconst *) logic       msb;
   (* anyconst *) logic [3:0] rxnb;                 // bits of a word, minus one
   logic                    on, valid, done, hunting;
   logic [3:0]              unused_rcnt, unused_rlen;
   logic [11:0]             unused_rc;
   logic                    unused_mid, unused_end, unused_last, unused_full, unused_over;
   logic [15:0]             unused_rsh, unused_rxd;

   assign on    = (step_q >= 6'd2);
   assign valid = on && (step_q >= 6'd3) && rx_valid;  // RXEN acts one clock later

   lu_rx u_rx (
      .clk(clk), .rst_n(1'b1), .rxen_i(on), .msb_i(msb), .hunt_cfg_i(!on && (step_q == '0) && hunt_old), .align_i(align),
      .rxnb_i(rxnb), .div_i(div), .div_we_i(div_we), .mid_i(mid), .sync_i(sync),
      .restart_i(restart && !on), .rx_bit_i(rx_bit), .rx_valid_i(on ? valid : rx_valid),
      .rx_cut_i(1'b0), .rxd_read_i(rxd_read), .cnt_rx_clk_o(unused_rc), .rx_mid_o(unused_mid), .rx_end_o(unused_end), .rx_hunt_o(hunting),
      .rx_last_o(unused_last), .rsh_o(unused_rsh), .cnt_rx_bit_o(unused_rcnt), .rxd_o(unused_rxd), .rlen_o(unused_rlen),
      .rfull_o(unused_full), .raise_rxf_o(done), .overrun_o(unused_over)
   );

   always_ff @(posedge clk) begin
      step_q  <= (step_q == '1) ? step_q : step_q + 6'd1;
      count <= !on ? '0 : done ? '0 : count + 5'(valid);
      if (on) begin
         not_hunting: assert (!hunting);
         word_end:    assert (done == (valid && (count == {1'b0, rxnb})));
      end
      whole_word: cover (done && on && (rxnb == 4'd7));
   end
endmodule

// A transmitter, switched off for one clock. Two copies that start with different values are equal from then on, in all that
// counts: the word that waits only if there is one, and the word that leaves only if there is one. For ever: it is an induction.
module recover_tx (
   input logic              clk,
   input logic              we, div_we, msb, align, txsync, rx_end, restart, stall, txen,
   input logic [15:0]       wdata, crc_half,
   input quartet_pkg::txc_t txc,
   input logic [11:0]       div, mid, rx_clk
);
   logic                    begun_q = 1'b0;        // the clock in which it was off has passed
   logic                    on;
   logic [1:0]              tx_bit, tx_end, tx_half, tx_act, full, half, txe, lost, under, flip, more;
   logic [1:0][3:0]         tag, left, pos;
   logic [1:0][15:0]        waits, leaves;
   logic [1:0][10:0]        control;
   logic [1:0][11:0]        clocks;

   assign on = begun_q && txen;

   for (genvar k = 0; k < 2; k++) begin : g_copy
      lu_tx u_tx (
         .clk(clk), .rst_n(1'b1), .txd_we_i(we), .wdata_i(wdata), .txc_i(txc), .txen_i(on), .msb_i(msb), .align_i(align),
         .txsync_i(txsync), .div_i(div), .div_we_i(div_we), .mid_i(mid), .cnt_rx_clk_i(rx_clk), .rx_end_i(rx_end), .restart_i(restart),
         .tx_stall_i(stall), .crc_half_i(crc_half), .tx_bit_o(tx_bit[k]), .tx_end_o(tx_end[k]), .tx_half_o(tx_half[k]),
         .tx_act_o(tx_act[k]), .tag_o(tag[k]), .tfull_o(full[k]), .tctl_half_o(half[k]), .raise_txe_o(txe[k]),
         .lost_word_o(lost[k]), .underrun_o(under[k]),
         // registers that recovery.py takes out of the module
         .tbuf_q(waits[k]), .tctl_q(control[k]), .tsh_q(leaves[k]), .tpos_q(pos[k]), .tflip_q(flip[k]), .cnt_tx_bit_q(left[k]),
         .tmore_q(more[k]), .cnt_tx_clk_q(clocks[k])
      );
   end

   always_ff @(posedge clk) begin
      begun_q <= 1'b1;
      if (begun_q) begin
         same_state:   assert ((tx_act[0] == tx_act[1]) && (full[0] == full[1]) && (clocks[0] == clocks[1]));
         same_waiting: assert (!full[0] || ((waits[0] == waits[1]) && (control[0] == control[1])));
         same_leaving: assert (!tx_act[0] || ((leaves[0] == leaves[1]) && (pos[0] == pos[1]) && (flip[0] == flip[1]) &&
                                              (left[0] == left[1]) && (more[0] == more[1]) && (tag[0] == tag[1])));
         same_events:  assert ((tx_end[0] == tx_end[1]) && (tx_half[0] == tx_half[1]) && (txe[0] == txe[1]) && (lost[0] == lost[1]) &&
                               (under[0] == under[1]) && (!tx_act[0] || (tx_bit[0] == tx_bit[1])));
      end
      second_word: cover (begun_q && tx_act[0] && full[0]);
   end
endmodule

// An eFPGA with any function, off for one clock: its flip-flops and its counter have the value of the reset. The only other
// flip-flops are pin_q, the pins one clock ago, and the configuration, which has to stay.
module recover_fabric (
   input logic                  clk,
   input quartet_pkg::fab_in_t  in,
   input logic                  enable,
   input logic [38:0]           we,
   input logic [15:0]           word
);
   logic                        was_off_q = 1'b0;
   logic [15:0]                 elem;
   logic [3:0]                  cnt;
   logic [1:0]                  pin, pin_late_q;
   quartet_pkg::fab_out_t       out;

   lu_fabric u_fabric (
      .clk(clk), .rst_n(1'b1), .en_i(enable), .in_i(in), .out_o(out), .cfg_we_i(we), .cfg_data_i(word),
      .elem_q(elem), .cnt_q(cnt), .pin_q(pin)      // registers that recovery.py takes out of the module
   );

   always_ff @(posedge clk) begin
      was_off_q  <= !enable;
      pin_late_q <= in.pin[1:0];
      if (was_off_q) begin
         cleared: assert ((elem == '0) && (cnt == '0) && (pin == pin_late_q));
      end
      off: assert (enable || (out == '0));
      answers: cover (was_off_q && enable && (out != '0));
   end
endmodule

// The configuration bits are latches. The gate of each one is open for one clock, and its data has to keep still in that
// clock and in the next one. From here on the blocks start from a reset, and the proof is an induction.

// The request side of the host port. Its data goes to the latches of the system registers and of the pins, whose gate opens in
// the clock after gnt or chip_we. So it has to keep still for two clocks after them. The distance between the events is what
// the next module proves.
module still_req (
   input logic              clk,
   input logic [3:0]        event_now,             // {take, want, written, cmd}
   input logic [15:0]       word, chip_rdata,
   input logic [1:0]        gnt,
   input logic [1:0][15:0]  rdata
);
   logic                    rst_n_q = 1'b0;
   logic [1:0]              served_q = '0;         // one and two clocks ago
   logic [2:0]              event_q = '0;          // some event, one to three clocks ago
   logic [27:0]             kept_q;
   logic                    chip_we, cluster, unused_served, unused_lost;
   logic [2:0]              state;
   logic [1:0]              req_sel;
   logic [11:0]             unused_raddr;
   logic [15:0]             unused_rdata;
   quartet_pkg::bus_req_t   req;

   host_req u_req (                                // with two clusters: recovery.py
      .clk(clk), .rst_n(rst_n_q), .word_i(word), .cmd_i(event_now[0]), .written_i(event_now[1]), .want_i(event_now[2]),
      .take_i(event_now[3]), .rdata_o(unused_rdata), .req_o(req), .req_sel_o(req_sel), .gnt_i(gnt), .rdata_i(rdata),
      .chip_we_o(chip_we), .chip_raddr_o(unused_raddr), .chip_rdata_i(chip_rdata), .served_o(unused_served), .lost_o(unused_lost),
      .state_q(state), .cluster_q(cluster)
   );

   always_comb begin
      one_event: assume ((event_now & (event_now - 4'd1)) == '0);
      distance:  assume ((event_now == '0) || (!event_q[0] && (event_now[2] || (event_q == '0))));
      in_reset:  assume (rst_n_q || (event_now == '0));
   end

   always_ff @(posedge clk) begin
      rst_n_q  <= 1'b1;
      event_q  <= {event_q[1:0], event_now != '0};
      served_q <= {served_q[0], chip_we || ((req_sel & gnt) != '0)};
      kept_q   <= {req.addr, req.data};
      if (rst_n_q) begin
         still: assert ((served_q == '0) || (kept_q == {req.addr, req.data}));
         // Why: a word of a cluster only waits while the command is for a cluster, unless a new command has just arrived.
         of_a_cluster: assert (cluster || (state == 3'b000) || ((state == 3'b010) && event_q[0]));
         known_state:  assert ((state <= 3'b010) || (state == 3'b100) || (state == 3'b110));
      end
      second_waits: cover (state == 3'b100);
   end
endmodule

// The serial side of the host port: its events are never two at once, and a word is complete or taken at least four clocks after
// any other event. Only the first bit of a word can come two clocks after the last of the word before.
module spi_events (
   input logic              clk,
   input logic              cs_n, sck, mosi,       // anything
   input logic [15:0]       rdata
);
   logic                    rst_n_q = 1'b0;
   logic [3:0]              event_now;
   logic [2:0]              event_q = '0;
   logic [1:0]              written_q = '0;
   logic [14:0]             kept_q;
   logic [15:0]             word;
   logic                    unused_miso, sck_late, cs_late_q = 1'b1;
   logic [3:0]              cnt;

   host_spi u_spi (
      .clk(clk), .rst_n(rst_n_q), .cs_n_i(cs_n), .sck_i(sck), .mosi_i(mosi), .miso_o(unused_miso), .word_o(word), .cmd_o(event_now[0]),
      .written_o(event_now[1]), .want_o(event_now[2]), .take_o(event_now[3]), .rdata_i(rdata), .cnt_bit_q(cnt), .sck_q(sck_late)
   );

   always_ff @(posedge clk) begin
      rst_n_q   <= 1'b1;
      event_q   <= rst_n_q ? {event_q[1:0], event_now != '0} : '0;
      written_q <= rst_n_q ? {written_q[0], event_now[1]} : '0;
      kept_q    <= word[15:1];
      cs_late_q <= cs_n;
      if (rst_n_q) begin
         one_event: assert ((event_now & (event_now - 4'd1)) == '0);
         distance:  assert ((event_now == '0) || (!event_q[0] && (event_now[2] || (event_q == '0))));
         word_kept: assert ((written_q == '0) || (kept_q == word[15:1]));
         // Why: after an event the counter is 0 or 1, and a rising edge needs a clock with sck at 0.
         early:     assert (!(event_q[0] && !cs_late_q) || (sck_late && (cnt <= 4'd1)));
         soon:      assert ((event_q[2:1] == '0) || (cnt <= 4'd2));
         first_0:   assert (!(written_q[0] && !cs_late_q) || (cnt == '0));
      end
      first_command: cover (event_now[0]);
   end
endmodule

// The registers of a line unit: here a thread writes too, so one write can follow another in the next clock.
module still_regs (
   input logic              clk,
   input logic              we, re,
   input logic [7:0]        addr,
   input logic [15:0]       wdata, rxd, rsh, stat, cap,
   input logic [31:0]       crc
);
   logic                    rst_n_q = 1'b0;
   logic [15:0]             data, kept_q, unused_rdata, unused_psel;
   logic [38:0]             fab_we;
   logic                    we_div, we_mid, we_sync, we_psel, we_polyl, we_polyh, we_seedl, we_seedh, busy;
   logic                    gate, gate_late_q;     // some gate is open now, or was in the clock before
   logic                    txd_we, crcl_we, rxd_read, lost;
   quartet_pkg::lu_ctrl_t   unused_ctrl;
   quartet_pkg::txc_t       unused_txc;
   logic [11:0]             unused_div, unused_mid;
   logic [7:0]              unused_sync;
   logic [31:0]             unused_poly, unused_seed;

   lu_regs u_regs (
      .clk(clk), .rst_n(rst_n_q), .we_i(we), .re_i(re), .addr_i(addr), .wdata_i(wdata), .rdata_o(unused_rdata), .rxd_i(rxd), .rsh_i(rsh),
      .stat_i(stat), .cap_i(cap), .crc_i(crc), .txd_we_o(txd_we), .crcl_we_o(crcl_we), .rxd_read_o(rxd_read), .cfg_lost_word_o(lost),
      .ctrl_o(unused_ctrl), .txc_o(unused_txc), .div_o(unused_div), .mid_o(unused_mid), .sync_o(unused_sync), .psel_o(unused_psel),
      .poly_o(unused_poly), .seed_o(unused_seed), .fab_cfg_we_o(fab_we), .cfg_data_o(data),
      .we_div_q(we_div), .we_mid_q(we_mid), .we_sync_q(we_sync), .we_psel_q(we_psel), .we_polyl_q(we_polyl), .we_polyh_q(we_polyh),
      .we_seedl_q(we_seedl), .we_seedh_q(we_seedh), .cfg_busy_q(busy)
   );

   assign gate = (fab_we != '0) || we_div || we_mid || we_sync || we_psel || we_polyl || we_polyh || we_seedl || we_seedh;

   always_ff @(posedge clk) begin
      rst_n_q     <= 1'b1;
      kept_q      <= data;
      gate_late_q <= rst_n_q && gate;
      if (rst_n_q) begin
         still:    assert (!gate_late_q || (kept_q == data));
         one_gate: assert (!gate || busy);
      end
      lost_word: cover (gate && lost);
   end
endmodule
