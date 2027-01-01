// Module    : dp83848_model
// Purpose   : simulation model of the DP83848J Ethernet PHY of Texas Instruments, as its station sees it: reset,
//             management frames on MDC and MDIO, the registers and the negotiation. No data path. It judges the
//             station: errors_o counts the broken rules.
// Interface : x1, rst_n, mdc, mdio and tx_en are the pins of the part. strap_i is the level of RXD_3..RXD_0 and COL.
//             partner_on_i and partner_i are the far end of the cable; sent_o, sent_valid_o and link_o show what
//             came of it. The bench gives MDIO its pull-up, of PULL strength (pullup or tri1), and the station
//             drives at STRONG strength: the model tells them apart by that.
// Latency   : MDIO changes MDIO_DELAY_NS after the rise of MDC (T2.3.1, 0 to 30 ns).
//
// Section, table and figure numbers are those of the data sheet SNLS250E (May 2008, revised April 2015).
//
// Rules that errors_o counts:
//   1  RESET_N low for less than 1 us, or no 1 us of stable 25 MHz on X1 during it (T2.2.4)
//   2  a frame that begins less than 3 us after a reset (T2.2.1, 6.4.6.2) or 167 ms after X1 started (T2.1.1)
//      (the sheet prints the 3 us of T2.2.1 as a nominal figure and the 167 ms as a minimum)
//   3  MDIO driven by the station changes within 10 ns of the rise of MDC (T2.3.2, T2.3.3)
//   4  MDC faster than 25 MHz (T2.3.4)
//   5  the station drives while the PHY does, or in the first turnaround bit of a read (6.4.3.2), or X on MDIO
//   6  TX_EN at 1 or X (no frames are to be sent)
//   7  a write that this design never needs: other registers than 0 and 4, other bits of 0 than 13, 12, 9, 8
//   8  no idle bit between two frames (6.4.3.3)
//
// FAULT: 0 none, 1 restart ignored, 2 register 4 written but the reset word sent, 3 bits 6 and 7 swapped on the way
// to the partner, 4 answers at address 0, 5 last bit of a read wrong, 6 writes ignored.

`timescale 1ns / 1ps

module dp83848_model #(
   parameter real    SECOND_NS        = 1.0e9,   // one second of the negotiation and of the 167 ms after power up
   parameter integer FAULT            = 0,
   parameter real    MDIO_DELAY_NS    = 30.0,    // T2.3.1: 0 to 30 ns
   parameter real    RESTART_CLEAR_NS = 1000.0,  // how long BMCR bit 9 reads 1; the sheet gives no figure
   parameter bit     LED_CFG_STRAP    = 1'b0,    // PHYCR bit 5. 0: pull-down on CRS (4.8: the bare chip reads 1)
   parameter bit     MDIX_EN_STRAP    = 1'b1     // PHYCR bit 15: internal pull-up on RX_ER (4.8)
) (
   input  wire        x1,
   input  wire        rst_n,
   input  wire        mdc,
   inout  wire        mdio,
   input  wire        tx_en,
   input  wire [4:0]  strap_i,
   input  wire        partner_on_i,
   input  wire [15:0] partner_i,
   output reg  [15:0] sent_o,
   output reg         sent_valid_o,
   output reg         link_o,
   output integer     errors_o
);

   localparam real EPS          = 0.001;
   localparam real T_RESET_NS   = 1000.0;   // T2.2.4: shortest reset pulse
   localparam real T_READY_NS   = 3000.0;   // T2.2.1: end of reset to the first preamble
   localparam real T_LATCH_NS   = 3000.0;   // T2.2.2: end of reset to the latch of the straps
   localparam real T_SOFT_NS    = 1000.0;   // 6.4.6.2: length of a software reset
   localparam real T_POWER_S    = 0.167;    // T2.1.1: seconds of stable X1 after power up
   localparam real T_SETUP_NS   = 10.0;     // T2.3.2
   localparam real T_HOLD_NS    = 10.0;     // T2.3.3
   localparam real T_MDC_NS     = 40.0;     // T2.3.4: 25 MHz

   localparam integer BREAK_MS  = 1500;     // 6.3.1.4: break_link_timer, about 1500 ms
   localparam integer TALK_MIN  = 500;      // 6.3.1.5: "approximately 2-3 seconds" for the whole; the sheet does not
   localparam integer TALK_MAX  = 3000;     //   say whether the break is in it, so the model covers both: 2 to 4.5 s
   localparam integer FAIL_MS   = 750;      // IEEE 802.3 clause 28, link_fail_inhibit_timer (750 to 1000 ms)
   localparam integer FORCED_MS = 1000;     // forced speed to link up; the sheet gives no figure

   localparam logic [15:0] ANAR_RESET = 16'h01E1;   // table 6-13, AN1 = AN0 = 1 by their pull-ups (4.8)

   // negotiation
   localparam integer AN_OFF = 0, AN_SILENT = 1, AN_TALK = 2, AN_FAIL = 3, AN_DONE = 4, AN_FWAIT = 5, AN_FUP = 6;
   // frame
   localparam integer F_HUNT = 0, F_IDLE = 1, F_ST = 2, F_OP = 3, F_PHY = 4, F_REG = 5, F_TA1 = 6, F_TA2 = 7,
                      F_DATA = 8;

   // registers
   logic [15:0] bmcr;          // bits 14..10, 8, 7
   logic [15:0] anar;
   logic [15:0] anlpar;
   logic [15:0] annptr;
   logic [15:0] phycr;
   logic        page_rx, lp_an, lp_np, remote_fault, an_complete, link_latch;
   real         restart_until;

   // negotiation
   integer      an_state, an_ms;
   logic [15:0] talk_word, used_partner;

   // resets and clock
   integer      reset_epoch, soft_done, latch_due;
   bit          had_reset, in_reset, power_done, early_counted, short_noted;
   real         t_ready, t_reset_low, t_x1, t_x1_run;
   integer      x1_edges, x1_best;

   // frames
   integer      frame, nbit, ones, unknown_reads;
   logic [1:0]  op;
   logic [4:0]  phy_field, reg_field;
   logic        ta1_bit, mine, is_read, idle_seen, other_read, x_counted, mdc_fast, tx_flag;
   logic [15:0] rdata, wdata;

   // MDIO driver and watch
   logic        phy_oe, phy_val;
   logic        mdio_before;
   bit          chg_station;
   real         t_rise, t_chg, t_phy;

   assign mdio = (phy_oe === 1'b1 && rst_n !== 1'b0) ? phy_val : 1'bz;

   // ------------------------------------------------------------------------------------------------------- errors
   task broke(input integer rule, input string what);
      errors_o = errors_o + 1;
      $display("dp83848 %m: rule %0d broken at %0.3f ns: %s", rule, $realtime, what);
   endtask

   task note(input string what);
      $display("dp83848 %m: %0.3f ns: %s", $realtime, what);
   endtask

   // ---------------------------------------------------------------------------------------------------- registers
   task set_link(input logic up);
      link_o = up;
      if (!up) link_latch = 1'b0;            // table 6-10 bit 2, latched low
   endtask

   task load_defaults;
      bmcr          = 16'h3100;              // table 6-9; bits 13 and 8 have no default in the sheet
      anar          = ANAR_RESET;
      anlpar        = 16'h0000;              // table 6-14
      annptr        = 16'h2001;              // table 6-17
      phycr         = {MDIX_EN_STRAP, 9'd0, LED_CFG_STRAP, phycr[4:0]};   // table 6-24
      page_rx       = 1'b0;
      lp_an         = 1'b0;
      lp_np         = 1'b0;
      remote_fault  = 1'b0;
      an_complete   = 1'b0;
      link_latch    = 1'b0;
      restart_until = 0.0;
   endtask

   task latch_straps;                        // 4.8, table 6-5
      phycr[4:0] = strap_i;
      bmcr[10]   = (strap_i === 5'd0);       // 6.4.4.1: address 0 strapped puts the MII in isolate
   endtask

   // ------------------------------------------------------------------------------------------------- negotiation
   function logic common(input logic [15:0] ours, input logic [15:0] theirs);
      common = ((ours[8:5] & theirs[8:5]) != 4'd0) && (ours[4:0] == theirs[4:0]);
   endfunction

   // a partner that has the forced speed is found by parallel detection
   function logic forced_ok(input logic fast);
      forced_ok = (partner_on_i === 1'b1) && (fast ? (partner_i[8:7] != 2'd0) : (partner_i[6:5] != 2'd0));
   endfunction

   task an_off;
      an_state     = AN_OFF;
      an_complete  = 1'b0;
      sent_valid_o = 1'b0;
      set_link(1'b0);
   endtask

   task an_start;                            // 6.3.1.4: link down and silent for the break_link_timer
      an_off();
      an_state = AN_SILENT;
      an_ms    = BREAK_MS;
   endtask

   task mode_start;                          // after a change of BMCR bits 13, 12, 11 or 8, or a reset
      an_off();
      if (bmcr[11]) an_state = AN_OFF;       // 6.4.7: only the registers stay on
      else if (bmcr[12]) an_start();
      else begin
         an_state = AN_FWAIT;
         an_ms    = FORCED_MS;
      end
   endtask

   task an_tick;                             // once each millisecond of SECOND_NS
      case ((rst_n === 1'b0) ? AN_OFF : an_state)
         AN_SILENT: begin
            an_ms = an_ms - 1;
            if (an_ms == 0) begin
               talk_word = (FAULT == 2) ? ANAR_RESET : anar;              // register 4 as the PHY begins to talk
               if (FAULT == 3) talk_word[7:6] = {talk_word[6], talk_word[7]};
               an_state  = AN_TALK;
               an_ms     = $urandom_range(TALK_MAX, TALK_MIN);
            end
         end
         AN_TALK: begin
            if (partner_on_i !== 1'b1) an_ms = $urandom_range(TALK_MAX, TALK_MIN);
            else begin
               an_ms = an_ms - 1;
               if (an_ms == 0) an_end();
            end
         end
         AN_FAIL: begin
            an_ms = an_ms - 1;
            if (an_ms == 0) an_start();
         end
         AN_FWAIT: begin
            if (!forced_ok(bmcr[13])) an_ms = FORCED_MS;
            else begin
               an_ms = an_ms - 1;
               if (an_ms == 0) begin
                  an_state = AN_FUP;
                  set_link(1'b1);
               end
            end
         end
         default: ;
      endcase
   endtask

   task an_end;                              // the words have been exchanged
      used_partner = partner_i;
      sent_o       = talk_word;
      sent_valid_o = 1'b1;
      anlpar       = partner_i | 16'h4000;   // table 6-14: bit 14, acknowledge
      page_rx      = 1'b1;                   // table 6-16
      lp_an        = 1'b1;
      lp_np        = partner_i[15];
      if (partner_i[13]) remote_fault = 1'b1;
      if (common(talk_word, partner_i)) begin
         an_state    = AN_DONE;
         an_complete = 1'b1;
         set_link(1'b1);
      end else begin
         an_state = AN_FAIL;
         an_ms    = FAIL_MS;
      end
   endtask

   initial forever #(SECOND_NS / 1000.0) an_tick();

   always @(partner_on_i or partner_i) begin // 6.3.1.4: a lost link starts the negotiation again
      if (an_state == AN_DONE && (partner_on_i !== 1'b1 || partner_i !== used_partner)) an_start();
      else if (an_state == AN_FUP && !forced_ok(bmcr[13])) mode_start();
   end

   // ------------------------------------------------------------------------------------------------ read, write
   // {100 full, 100 half, 10 full, 10 half} of the abilities both ends have: 6.3.1.2, priority
   function logic [3:0] speed_bits(input logic [3:0] both);
      if (an_state == AN_FUP) speed_bits = bmcr[13] ? (bmcr[8] ? 4'b1000 : 4'b0100) : (bmcr[8] ? 4'b0010 : 4'b0001);
      else if (an_state != AN_DONE) speed_bits = 4'b0000;
      else speed_bits = both[3] ? 4'b1000 : both[2] ? 4'b0100 : both[1] ? 4'b0010 : 4'b0001;
   endfunction

   function logic [1:0] pause_bits;          // {receive, transmit}: IEEE 802.3 table 28B-3
      logic lp, la, pp, pa;
      logic [3:0] speed;
      speed = speed_bits(talk_word[8:5] & used_partner[8:5]);
      {la, lp} = talk_word[11:10];
      {pa, pp} = used_partner[11:10];
      pause_bits = 2'b00;
      if (an_state == AN_DONE && (speed[3] || speed[1])) begin
         if (lp && pp) pause_bits = 2'b11;
         else if (!lp && la && pp && pa) pause_bits = 2'b01;
         else if (lp && la && !pp && pa) pause_bits = 2'b10;
      end
   endfunction

   task read_reg(input logic [4:0] number, output logic [15:0] value);
      logic [3:0] speed;
      logic       fast;
      speed = speed_bits(talk_word[8:5] & used_partner[8:5]);
      fast  = link_o && (speed[3] || speed[2]);
      value = 16'h0000;
      case (number)
         5'd0: value = {1'b0, bmcr[14:10], ($realtime < restart_until), bmcr[8:7], 7'd0};
         5'd1: begin                          // table 6-10
            value        = {5'b01111, 4'd0, 1'b1, an_complete, remote_fault, 1'b1, link_latch, 1'b0, 1'b1};
            link_latch   = link_o;
            remote_fault = 1'b0;
         end
         5'd2: value = 16'h2000;              // table 6-11
         5'd3: value = 16'h5C90;              // table 6-12
         5'd4: value = anar;
         5'd5: value = anlpar;
         5'd6: begin                          // table 6-16
            value   = {12'd0, lp_np, 1'b1, page_rx, lp_an};
            page_rx = 1'b0;
         end
         5'd7: value = annptr;
         5'd16: value = {5'd0, fast, fast, page_rx, 1'b0, remote_fault, 1'b0, an_complete, bmcr[14],    // table 6-18
                         link_o && (speed[3] || speed[1]), link_o && (speed[1] || speed[0]), link_o};
         5'd20, 5'd21: value = 16'h0000;      // tables 6-19, 6-20: counters, nothing is received here
         5'd25: value = {phycr[15:14], pause_bits(), phycr[11:0]};
         default: begin
            case (number)                     // registers the station has no use for: reset values of the sheet
               5'd22: value = 16'h0100;       // table 6-21
               5'd23: value = 16'h0001;       // table 6-22
               5'd26: value = 16'h0804;       // table 6-25
               5'd29: value = 16'h6011;       // table 6-27
               default: value = 16'h0000;
            endcase
            unknown_reads = unknown_reads + 1;
            note($sformatf("read of register %0d (%0d reads of such registers so far)", number, unknown_reads));
         end
      endcase
   endtask

   task soft_reset;                          // 6.4.6.2
      reset_epoch   = reset_epoch + 1;
      load_defaults();
      an_off();
      frame         = F_HUNT;
      ones          = 0;
      short_noted   = 0;
      early_counted = 0;
      t_ready       = $realtime + T_SOFT_NS + T_READY_NS;
      soft_done    <= #(T_SOFT_NS) reset_epoch;
   endtask

   always @(soft_done) begin                 // the end of a software reset: strapped again
      if (soft_done == reset_epoch) begin
         latch_straps();
         mode_start();
      end
   end

   task write_reg(input logic [4:0] number, input logic [15:0] value);
      logic [15:0] old;
      if (number != 5'd0 && number != 5'd4) broke(7, $sformatf("write of %h to register %0d", value, number));
      else if (number == 5'd0 && (value & ~16'h3300) != 16'd0) broke(7, $sformatf("write of %h to register 0", value));
      case ((FAULT == 6) ? 5'd1 : number)    // register 1 is read only: nothing happens
         5'd0: begin
            if (value[15]) soft_reset();
            else begin
               old  = bmcr;
               bmcr = value & 16'h7D80;       // table 6-9: bit 9 clears itself, bits 6..0 are read only
               if (bmcr[12:11] != old[12:11] || (!bmcr[12] && (bmcr[13] != old[13] || bmcr[8] != old[8])))
                  mode_start();
               if (value[9] && bmcr[12] && FAULT != 1) begin
                  restart_until = $realtime + RESTART_CLEAR_NS;
                  if (!bmcr[11]) an_start();
               end
            end
         end
         5'd4: anar = value & ~16'h4200;      // table 6-13: bits 14 and 9 read 0
         5'd7: annptr = value & 16'hB7FF;     // table 6-17
         5'd25: phycr = value & 16'hC5BF;     // table 6-24
         default: ;
      endcase
   endtask

   // ------------------------------------------------------------------------------------------------------- frames
   task drive(input logic enable, input logic value);
      t_phy   = $realtime + MDIO_DELAY_NS;
      phy_oe  <= #(MDIO_DELAY_NS) enable;
      phy_val <= #(MDIO_DELAY_NS) value;
   endtask

   task lose_sync(input string why);          // 6.4.3.2: 32 ones again
      note({why, ": 32 ones are needed again"});
      frame       = F_HUNT;
      ones        = 0;
      short_noted = 0;
   endtask

   task contention(input string what);
      if (!x_counted) broke(5, what);
      x_counted = 1'b1;
   endtask

   task take_bit(input logic b);
      string strength;
      logic  broken_frame;
      broken_frame = (frame != F_HUNT && frame != F_IDLE && b !== 1'b0 && b !== 1'b1);
      if (broken_frame) begin
         drive(1'b0, 1'b0);
         lose_sync("MDIO unknown inside a frame");
      end
      case (broken_frame ? F_HUNT : frame)
         F_HUNT: begin                        // 6.4.3.2, 6.4.3.3
            if (b === 1'b1 && power_done && $realtime >= t_ready - EPS) begin
               ones = ones + 1;
               if (ones == 32) begin
                  frame     = F_IDLE;
                  idle_seen = 1'b1;
               end
            end else begin
               if (b === 1'b0 && ones >= 2 && !short_noted) begin
                  note($sformatf("frame ignored: it came after %0d ones, 32 are needed", ones));
                  short_noted = 1;
               end
               ones = 0;
            end
         end
         F_IDLE: begin
            if (b === 1'b1) idle_seen = 1'b1;
            else if (b === 1'b0) begin
               if (!idle_seen) begin
                  broke(8, "no idle bit between two frames");
                  lose_sync("frame without an idle bit before it");
               end else frame = F_ST;
            end
         end
         F_ST: begin
            if (b !== 1'b1) lose_sync("invalid start");
            else begin
               frame = F_OP;
               nbit  = 0;
            end
         end
         F_OP: begin
            op   = {op[0], b};
            nbit = nbit + 1;
            if (nbit == 2) begin
               if (op != 2'b10 && op != 2'b01) lose_sync("invalid opcode");
               else begin
                  is_read = (op == 2'b10);
                  frame   = F_PHY;
                  nbit    = 0;
               end
            end
         end
         F_PHY: begin
            phy_field = {phy_field[3:0], b};
            nbit      = nbit + 1;
            if (nbit == 5) begin
               frame = F_REG;
               nbit  = 0;
            end
         end
         F_REG: begin
            reg_field = {reg_field[3:0], b};
            nbit      = nbit + 1;
            if (nbit == 5) begin
               mine       = (phy_field == ((FAULT == 4) ? 5'd0 : phycr[4:0]));
               other_read = is_read && !mine;
               if (is_read && mine) begin
                  read_reg(reg_field, rdata);
                  if (FAULT == 5) rdata[0] = ~rdata[0];
               end
               frame = F_TA1;
            end
         end
         F_TA1: begin
            ta1_bit  = b;
            strength = $sformatf("%v", mdio);
            if (is_read && (strength.substr(0, 1) == "St" || strength.substr(0, 1) == "Su"))
               contention("the station drives MDIO in the first turnaround bit of a read");
            if (is_read && mine) drive(1'b1, 1'b0);
            frame = F_TA2;
         end
         F_TA2: begin
            if (!is_read && !(ta1_bit === 1'b1 && b === 1'b0)) lose_sync("invalid turnaround");
            else begin
               if (is_read && mine) drive(1'b1, rdata[15]);
               frame = F_DATA;
               nbit  = 0;
            end
         end
         F_DATA: begin
            wdata = {wdata[14:0], b};
            nbit  = nbit + 1;
            if (is_read && mine) drive(nbit < 16, rdata[(15 - nbit) & 15]);
            if (nbit == 16) begin
               frame     = F_IDLE;
               idle_seen = 1'b0;
               if (!is_read && mine) write_reg(reg_field, wdata);
            end
         end
         default: frame = F_HUNT;
      endcase
   endtask

   always @(posedge mdc) begin
      if (rst_n !== 1'b0) begin
         if (t_rise >= 0.0 && $realtime - t_rise < T_MDC_NS - EPS) begin
            if (!mdc_fast) broke(4, $sformatf("MDC period of %0.3f ns", $realtime - t_rise));
            mdc_fast = 1'b1;
         end else mdc_fast = 1'b0;
         if (chg_station && $realtime - t_chg < T_SETUP_NS - EPS)
            broke(3, $sformatf("setup of MDIO is %0.3f ns", $realtime - t_chg));
         chg_station = 0;
         t_rise      = $realtime;
         if (frame == F_HUNT || frame == F_IDLE) other_read = 1'b0;
         if (had_reset && mdio !== 1'b0 && mdio !== 1'b1) contention("MDIO is unknown at a rise of MDC");
         else if (frame == F_HUNT || frame == F_IDLE) x_counted = 1'b0;
         if (mdio === 1'b0 && (!power_done || $realtime < t_ready - EPS) && !early_counted) begin
            broke(2, power_done ? "a frame begins less than 3 us after a reset"
                                : "a frame begins less than 167 ms after X1 began to run");
            early_counted = 1;
         end
         take_bit(mdio);
      end
   end

   // who changes MDIO, and when: setup and hold are for the station only
   always @(mdio) begin
      if (rst_n !== 1'b0 && (mdio === 1'b0 || mdio === 1'b1) && (mdio_before === 1'b0 || mdio_before === 1'b1)
          && phy_oe !== 1'b1 && !other_read && !($realtime - t_phy < EPS && $realtime - t_phy > -EPS)) begin
         t_chg       = $realtime;
         chg_station = 1;
         if (t_rise >= 0.0 && $realtime - t_rise < T_HOLD_NS - EPS) begin
            broke(3, $sformatf("hold of MDIO is %0.3f ns", $realtime - t_rise));
            chg_station = 0;
         end
      end
      mdio_before = mdio;
   end

   always @(mdio) begin
      if (mdio === 1'bx && phy_oe === 1'b1) begin
         #0.01;
         if (mdio === 1'bx && phy_oe === 1'b1 && rst_n !== 1'b0) contention("the station drives against the PHY");
      end
   end

   // ---------------------------------------------------------------------------------------------- clock and reset
   task check_tx_en;
      logic bad;
      bad = (tx_en === 1'b1 || tx_en === 1'bx);
      if (had_reset && bad && !tx_flag) broke(6, $sformatf("TX_EN is %b", tx_en));
      tx_flag = had_reset && bad;
   endtask

   always @(tx_en) check_tx_en();

   always @(posedge x1) begin
      bit good;
      good = (t_x1 >= 0.0) && ($realtime - t_x1 >= 39.0 - EPS) && ($realtime - t_x1 <= 41.0 + EPS);
      if (in_reset) begin                     // T2.2.4: 25 periods of 40 ns make the 1 us
         x1_edges = (good && t_x1 > t_reset_low) ? x1_edges + 1 : 1;
         if (x1_edges > x1_best) x1_best = x1_edges;
      end
      if (!power_done) begin                  // T2.1.1: X1 stable for 167 ms
         if (!good) t_x1_run = $realtime;
         else if ($realtime - t_x1_run >= T_POWER_S * SECOND_NS - EPS) begin
            power_done = 1;
            if (!had_reset && !in_reset) begin // 6.4.6: the part resets itself at power up
               latch_straps();
               mode_start();
            end
         end
      end
      t_x1 = $realtime;
   end

   task reset_begin;
      in_reset    = 1;
      reset_epoch = reset_epoch + 1;
      t_reset_low = $realtime;
      x1_edges    = 0;
      x1_best     = 0;
      frame       = F_HUNT;
      ones        = 0;
      phy_oe      = 1'b0;
      an_off();
   endtask

   task reset_end;
      in_reset = 0;
      if ($realtime - t_reset_low < T_RESET_NS - EPS)
         broke(1, $sformatf("reset pulse of %0.3f ns", $realtime - t_reset_low));
      else if (x1_best < 25)
         broke(1, "X1 did not run at 25 MHz for 1 us during the reset");
      had_reset     = 1;
      phy_oe        = 1'b0;
      frame         = F_HUNT;
      ones          = 0;
      short_noted   = 0;
      early_counted = 0;
      chg_station   = 0;
      t_ready       = $realtime + T_READY_NS;
      load_defaults();
      mode_start();
      check_tx_en();
      latch_due    <= #(T_LATCH_NS) reset_epoch;
   endtask

   always @(latch_due) if (latch_due == reset_epoch) latch_straps();

   always @(rst_n) begin
      if (rst_n === 1'b0 && !in_reset) reset_begin();
      else if (rst_n === 1'b1 && in_reset) reset_end();
   end

   initial begin
      errors_o      = 0;
      sent_o        = 16'h0000;
      sent_valid_o  = 1'b0;
      link_o        = 1'b0;
      an_state      = AN_OFF;
      an_ms         = 0;
      talk_word     = 16'h0000;
      used_partner  = 16'h0000;
      reset_epoch   = 0;
      soft_done     = 0;
      latch_due     = 0;
      had_reset     = 0;
      in_reset      = 0;
      power_done    = 0;
      early_counted = 0;
      short_noted   = 0;
      t_ready       = 0.0;
      t_reset_low   = 0.0;
      t_x1          = -1.0;
      t_x1_run      = 0.0;
      frame         = F_HUNT;
      ones          = 0;
      nbit          = 0;
      unknown_reads = 0;
      other_read    = 1'b0;
      x_counted     = 1'b0;
      mdc_fast      = 1'b0;
      tx_flag       = 1'b0;
      phy_oe        = 1'b0;
      phy_val       = 1'b0;
      mdio_before   = 1'bz;
      chg_station   = 0;
      t_rise        = -1.0;
      t_chg         = 0.0;
      t_phy         = -1.0e9;
      phycr         = 16'h0000;
      load_defaults();
      #0;                                    // RESET_N that is low from the start makes no edge
      if (rst_n === 1'b0 && !in_reset) reset_begin();
   end

endmodule
