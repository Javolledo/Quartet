// The threads and the line units of one cluster, written from sections 2 to 10 of the specification, for rehearse.py.
// Files: prog.hex, data.hex (1024 words each), wave.hex (clock of each change and the levels of the pins 0 to 3).
module unit #(parameter U = 0, DIV = 0, MID = 0, SYNC = 0, POLY = 0, SEED = 0, CTRL = 0, TXC = 0, PHASE = 0)
   (input clk, input start, input [15:0] now, input [3:0] pin, output [3:0] line, input wr, input rd, input [3:0] addr, input [15:0] wd,
    input [3:0] clear, output reg [3:0] flag, output reg [15:0] q);
   reg [15:0] tbuf, tsh, rsh, rxd, cap; reg [12:0] ctrl; reg [10:0] txc, tctl; reg [11:0] div, mid, tc, rc; reg [31:0] crc, poly, seed;
   reg [7:0] sync; reg [3:0] tpos, tcnt, tag, rcnt, rnb, rlen; reg tfull, tact, tmore, ron, hunt, rfull; reg [1:0] pin_q, ev_q;
   reg [15:0] early;                                              // bits since the receiver looks for the start pattern
   wire txen = ctrl[0], rxen = ctrl[1], msb = ctrl[2], faben = ctrl[7], follow = ctrl[12];
   wire [3:0] f_line; wire f_bit, f_valid, f_stall, f_restart, f_cbit, f_cvalid, f_cut; wire [1:0] f_ev;
   assign line = faben ? f_line : 0;
   wire rx_bit = faben & f_bit, rx_valid = faben & f_valid, tx_stall = faben & f_stall, restart = faben & f_restart;
   wire crc_bit = faben & f_cbit, crc_valid = faben & f_cvalid, rx_cut = faben & f_cut; wire [1:0] ev = faben ? f_ev : 0;
   wire rx_end = rc == div - 12'd1, rx_mid = rc == mid, tx_end = tact & (follow ? rx_end : tc == div - 12'd1);
   wire tx_half = (follow ? rc : tc) < mid, tx_bit = tsh[tpos];
   wire [3:0] size = rcnt == 0 ? ctrl[11:8] : rnb;
   wire rx_last = ~hunt & rcnt == size;
   wire flush = restart & ctrl[6];
   wire load = txen & tfull & ~flush & (tact ? tx_end & ~tx_stall & tcnt == 0 : ~follow | rx_end);
   generate if (U) begin : g_b
      fabric_b f (.clk(clk), .rst_n(faben), .pin(pin), .pin_q(pin_q), .tx_bit(tx_bit), .tx_end(tx_end), .tx_half(tx_half), .tx_act(tact),
         .rx_mid(rx_mid), .rx_end(rx_end), .crc_msb(crc[31]), .rx_hunt(hunt), .rx_last(rx_last), .tag(tag), .line(f_line), .rx_bit(f_bit),
         .rx_valid(f_valid), .tx_stall(f_stall), .restart(f_restart), .ev(f_ev), .crc_bit(f_cbit), .crc_valid(f_cvalid), .rx_cut(f_cut));
   end else begin : g_a
      fabric_a f (.clk(clk), .rst_n(faben), .pin(pin), .pin_q(pin_q), .tx_bit(tx_bit), .tx_end(tx_end), .tx_half(tx_half), .tx_act(tact),
         .rx_mid(rx_mid), .rx_end(rx_end), .crc_msb(crc[31]), .rx_hunt(hunt), .rx_last(rx_last), .tag(tag), .line(f_line), .rx_bit(f_bit),
         .rx_valid(f_valid), .tx_stall(f_stall), .restart(f_restart), .ev(f_ev), .crc_bit(f_cbit), .crc_valid(f_cvalid), .rx_cut(f_cut));
   end endgenerate
   wire [15:0] shifted = msb | hunt ? {rsh[14:0], rx_bit} : (rsh & ~(16'd1 << rcnt)) | ({15'd0, rx_bit} << rcnt);
   wire [15:0] next = rx_valid ? shifted : rsh;
   wire [4:0] n = rcnt + rx_valid;
   wire done = ron & ~flush & ~hunt & ((rx_valid & rcnt == size) | (rx_cut & n > 0));
   wire [31:0] crc_next = (crc << 1) ^ (crc[31] ^ crc_bit ? poly : 0);
   wire [31:0] v = crc_valid ? crc_next : crc; wire [31:0] w; wire [7:0] turned; genvar k;
   generate for (k = 0; k < 32; k = k + 1) begin : g_w assign w[k] = v[31 - k]; end
      for (k = 0; k < 8; k = k + 1) begin : g_t assign turned[k] = next[7 - k]; end endgenerate
   wire [15:0] half = (msb ? (tctl[9] ? v[15:0] : v[31:16]) : (tctl[9] ? w[31:16] : w[15:0])) ^ {16{ctrl[5]}};
   wire wr_txd = wr & addr == 0;
   wire [3:0] raise = {ev[1] & ~ev_q[1], ev[0] & ~ev_q[0], done, load | ((~txen | flush) & tfull)};
   always @* case (addr)
      2: q = rxd;  3: q = rsh;  4: q = {rlen, rcnt, 2'b0, ev, rfull, hunt, tfull, tact};  6: q = cap;  9: q = crc[15:0];  10: q = crc[31:16];
      default: q = 0;
   endcase
   initial ctrl = 0;                                              // FABEN is 0 after reset, and that clears the eFPGA
   always @(posedge clk) pin_q <= pin[1:0];
   always @(posedge clk) if (start) begin
      ctrl <= CTRL; txc <= TXC; div <= DIV; mid <= MID; sync <= SYNC; poly <= POLY; seed <= SEED; crc <= SEED; flag <= 0; cap <= 0;
      tbuf <= 0; tsh <= 0; rsh <= 0; rxd <= 0; tctl <= 0; tc <= 0; rc <= PHASE; tpos <= 0; tcnt <= 0; tag <= 0; rcnt <= 0; rnb <= 0; rlen <= 0;
      tfull <= 0; tact <= 0; tmore <= 0; ron <= 0; hunt <= 0; rfull <= 0; ev_q <= 0;
   end else begin
      ev_q <= ev;
      flag <= (flag & ~clear & ~{2'b0, rd & addr == 2, 1'b0}) | raise;
      if (raise[2]) cap <= now;
      if (~txen | flush) begin tact <= 0; tfull <= 0; tc <= 0; end
      else if (load) begin
         tsh <= tctl[8] ? half : tbuf; tcnt <= tctl[3:0]; tag <= tctl[7:4]; tpos <= ~msb ? 4'd0 : tctl[8] ? 4'd15 : tctl[3:0]; tmore <= tctl[10];
         tc <= 0; tact <= 1; tfull <= 0;
      end else if (tact) begin
         tc <= tx_end ? 12'd0 : tc + 12'd1;
         if (tx_end & ~tx_stall) begin
            if (tcnt == 0) begin tact <= 0; if (tmore) $display("error %0d: no next word at %0d", U, now); end
            else begin tcnt <= tcnt - 4'd1; tpos <= msb ? tpos - 4'd1 : tpos + 4'd1; end
         end
      end
      if (~tact & ~load) tag <= txc[7:4];
      if (wr_txd) begin
         if (txen) begin tbuf <= wd; tctl <= txc; tfull <= 1; end
         if (~txen | (tfull & ~load & ~flush)) $display("error %0d: a word to send is lost at %0d", U, now);
      end
      rc <= restart | rx_end ? 12'd0 : rc + 12'd1; ron <= rxen;
      if (~ron | flush) begin hunt <= ctrl[3]; rcnt <= 0; early <= 1; end
      else if (hunt) begin
         rsh <= next;
         if (rx_valid) begin
            early <= early + 16'd1;
            if (rcnt < 7) rcnt <= rcnt + 4'd1;
            else if ((msb ? next[7:0] : turned) == sync) begin hunt <= 0; rcnt <= 0; $display("sync %0d %0d", U, early); end
         end
      end else begin
         rsh <= next; rnb <= size;
         if (done) begin rxd <= next & ~(16'hFFFF << n); rlen <= n - 5'd1; rcnt <= 0; end else rcnt <= n[3:0];
      end
      rfull <= done | (rfull & ~(rd & addr == 2));
      if (done & rfull & ~(rd & addr == 2)) $display("error %0d: a received word is lost at %0d", U, now);
      if ((wr & addr == 9) | (ctrl[4] & hunt & ~tact)) crc <= seed; else if (crc_valid) crc <= crc_next;
      if (wr) case (addr)
         1: txc <= wd;  5: ctrl <= wd;  6: div <= wd;  7: sync <= wd;  11: poly[15:0] <= wd;  12: poly[31:16] <= wd;
         13: seed[15:0] <= wd;  14: seed[31:16] <= wd;  15: mid <= wd;  default: ;
      endcase
      if (wr & addr == 6) begin tc <= 0; rc <= 0; end
   end
endmodule

module rehearse;
   parameter N = 1, LAST = 1000, RUN = 1, DIV = 0, MID = 0, SYNC = 0, POLY0 = 0, SEED0 = 0, POLY1 = 0, SEED1 = 0, CTRL = 0, PAGE = 0;
   parameter TXC = 0, TWO = 1, WATCH = 0, DIV1 = DIV, MID1 = MID, PHASE = 0;
   // The second unit answers on the wire. A change with bit 4 waits until the answer is over, and all that follow start from there
   parameter ANSWER = 0, IDLE = 0, DRAIN = 0, PATIENCE = 100000;
   // The second unit makes CLK on its line 1 for a device. A change with bit 6 waits for the edge that begins a cycle, as with bit 4. Bit 7
   // forgets an edge that came before. EDGE: the level of CLK after that edge
   parameter ASKED = 0, EDGE = 0; reg asks = 0, was_clk = 0;
   // Bit 8 waits until CLK has not moved for STILL clocks. With an answer the thread enables the pin of data
   parameter STILL = 0; reg [31:0] moved = 0; reg held = 0;
   reg [31:0] offset = 0, quiet = 0; reg was_on = 0, gone = 0;
   reg [15:0] prog [0:1023], data [0:1023]; reg [47:0] wave [0:N-1];
   reg [3:0] shown = 4'hx;
   reg clk = 0, start = 1; reg [31:0] now = 0; integer at = 0, i;
   reg [3:0] level, first, pins; reg [1:0] cross0 = 0, cross1 = 0; wire [3:0] line0, line1;
   reg [9:0] pc [0:3]; reg [15:0] r [0:31]; reg z [0:3], neg [0:3], stale [0:3]; reg [15:0] due [0:3];
   always #5 clk = ~clk;
   initial begin
      $readmemh("prog.hex", prog); $readmemh("data.hex", data); $readmemh("wave.hex", wave);
      level = wave[0][3:0]; first = level; pins = level;
      for (i = 0; i < 4; i = i + 1) begin pc[i] = i * 256; z[i] = 0; neg[i] = 0; stale[i] = 0; due[i] = 0; end
      for (i = 0; i < 32; i = i + 1) r[i] = $random;
      #18 start = 0;
   end
   wire on = line1[1];
   wire [3:0] seen1 = {line1[3:1], line1[0] & (held | ~ASKED[0])};
   wire shows = ANSWER ? line1[0] : line0[0];                     // the chip has a first level on the wire. A change with bit 5 waits for it
   wire data_wire = ANSWER == 0 ? level[0] : DRAIN ? level[0] & ~line1[0] : (ASKED ? held : on) ? line1[0] ^ IDLE[0] : level[0];
   always @(posedge clk) begin
      now <= now + 1; first <= {level[3:2], ASKED ? line1[1] : level[1], data_wire}; pins <= first; cross0 <= line0[3:2]; cross1 <= line1[3:2];
      was_on <= on; if (was_on & ~on) gone = 1;
      if (ASKED && ANSWER && held && level[0] != IDLE[0]) $display("error 2: two drivers at %0d", now);
      was_clk <= line1[1]; if (line1[1] != was_clk) moved = now; if (ASKED && line1[1] != was_clk && line1[1] == EDGE) asks = 1;
      while (at < N && (wave[at][4] ? gone : wave[at][6] ? asks : wave[at][47:16] + offset <= now
                        && (wave[at][8] ? now - moved > STILL : ~wave[at][5] | shows))) begin
         if (wave[at][7]) asks = 0;
         if (wave[at][6]) begin offset = now - wave[at][47:16]; asks = 0; $display("cycle %0d", now); end
         else if (wave[at][4] | wave[at][5] | wave[at][8]) begin offset = now - wave[at][47:16]; gone = 0; $display("resume %0d", now); end
         else level = wave[at][3:0];
         at = at + 1; quiet = now;
      end
      if (WATCH && !start && line0 !== shown) begin $display("line %0d %b", now, line0); shown <= line0; end
      if (ANSWER && !start && seen1 !== shown) begin $display("line %0d %b", now, seen1); shown <= seen1; end
      if ((at >= N && now >= LAST + offset) || ((ANSWER || WATCH || ASKED) && now > LAST + PATIENCE && now - quiet > PATIENCE)) begin
         $display("end"); $finish;
      end
   end
   // ---- the thread of this clock
   wire [1:0] t = now[1:0]; wire run = RUN[t] & ~start;
   wire [15:0] ins = run ? prog[pc[t]] : 16'd0; wire [3:0] op = ins[15:12]; wire [2:0] di = ins[11:9], si = ins[8:6];
   wire [15:0] d = r[{t, di}], s = r[{t, si}]; wire [15:0] ahead = now[15:0] - due[t];
   wire is_due = ~ahead[15] | stale[t];
   wire [11:0] address = si < 6 ? s[11:0] + ins[5:0] : si == 6 ? {2'b0, t, 2'b0, ins[5:0]} : ins[5:4] == 0 ? {3'b010, t[1], 4'h0, ins[3:0]}
                       : ins[5:4] == 1 ? {3'b010, ~t[1], 4'h0, ins[3:0]} : ins[5:4] == 2 ? {8'h60, ins[3:0]} : {2'b0, t ^ 2'd1, 4'h0, ins[3:0]};
   wire ld = run & op == 11, st = run & op == 12; wire [15:0] q0, q1; wire [3:0] flag0, flag1;
   wire [15:0] value = address < 1024 ? data[address[9:0]] : address[11:8] == 4 ? q0 : address[11:8] == 5 ? q1 : address == 12'h609 ? now[15:0] : 0;
   wire [7:0] flags = t[1] ? {flag0, flag1} : {flag1, flag0};
   wire [7:0] seen = ins[9] ? flags & ins[7:0] : 0; wire waits = run & op == 15;
   wire finishes = seen != 0 | ins[10] | (ins[8] & is_due);
   wire [7:0] taken = waits & finishes ? seen : 0;
   wire level_now = ins[11:8] < 4 ? pins[ins[9:8]] : 1'b0;
   wire [15:0] imm = {8'd0, ins[7:0]}; reg [15:0] y; reg sets, put;
   wire [9:0] jump = pc[t] + {ins[8], ins[8:0]};
   wire [7:0] taken0 = t[1] ? {4'd0, taken[7:4]} : {4'd0, taken[3:0]}, taken1 = t[1] ? {4'd0, taken[3:0]} : {4'd0, taken[7:4]};
   always @* begin
      y = 0; sets = 0; put = 0;
      case (op)
         1: begin y = ins[8] ? {ins[7:0], d[7:0]} : imm; put = 1; end
         2: begin y = ins[8] ? d & imm : d + {{8{ins[7]}}, ins[7:0]}; put = 1; sets = 1; end
         3: begin
            put = ins[3:0] != 13; sets = ins[3:0] < 8 | ins[3:0] == 10;
            case (ins[3:0])
               0: y = d + s;  1: y = d - s;  2: y = d & s;  3: y = d | s;  4: y = d ^ s;  5: y = ~s;  6: y = s << 1;  7: y = s >> 1;
               8: y = s;  9: y = {s[7:0], s[15:8]};  10: y = ^s;  11: y = now[15:0];  12: y = 0;  14: y = {6'd0, t, s[7:0]};
               15: y = {s[3:0], s[15:4]};  default: ;
            endcase
         end
         5: begin y = d - 1; put = 1; end
         11: begin y = value; put = 1; end
         default: ;
      endcase
   end
   always @(posedge clk) if (~start) begin
      if (ahead >= 16'h7FFC & ~ahead[15]) stale[t] <= 1;
      if (run) begin
         pc[t] <= pc[t] + 10'd1;
         if (put) r[{t, di}] <= y;
         if (sets) begin z[t] <= y == 0; neg[t] <= y[15]; end
         case (op)
            0: if (ins[11:8] == 2 && !WATCH) begin
               $write("frame %0d %0d %h:", t, now, data[r[{t, 3'd4}] & 1023]);
               for (i = 1; i <= (data[r[{t, 3'd4}] & 1023] & 255); i = i + 1) $write(" %h", data[(r[{t, 3'd4}] + i) & 1023]);
               $display; data[PAGE + 1] <= data[PAGE];
            end
            3: if (ins[3:0] == 13) begin z[t] <= d == s; neg[t] <= d < s; end
            4: case (ins[11:9])
               0: pc[t] <= jump;  1: if (z[t]) pc[t] <= jump;  2: if (~z[t]) pc[t] <= jump;  3: if (neg[t]) pc[t] <= jump;
               4: if (~neg[t]) pc[t] <= jump;  5: if (is_due) pc[t] <= jump;  6: if (~is_due) pc[t] <= jump;  7: pc[t] <= s[9:0];
            endcase
            5: if (y != 0) pc[t] <= jump;
            8: if (ins[11:8] == 0) held <= ins[6];
            9: if (level_now == ins[7] | ins[5] | (ins[6] & is_due)) begin z[t] <= level_now != ins[7]; neg[t] <= 0; end
               else pc[t] <= pc[t];
            10: case (ins[8:7])
               0: if (is_due) due[t] <= due[t] + d; else pc[t] <= pc[t];
               2'b10, 2'b11: ;
               default: ;
            endcase
            12: if (address < 1024) data[address[9:0]] <= d;
            13: begin
               if (ins[8]) begin z[t] <= (d & imm) == 0; neg[t] <= 0; end else begin z[t] <= d == imm; neg[t] <= d < imm; end
            end
            14: begin r[{t, di}] <= pc[t] + 10'd1; pc[t] <= jump; end
            15: if (finishes) begin z[t] <= seen == 0; neg[t] <= 0; if (ins[11]) r[{t, 3'd7}] <= {8'd0, seen}; end
                else pc[t] <= pc[t];
            default: ;
         endcase
         if (op == 10 & ins[8:7] == 2'b01) begin due[t] <= now[15:0] + d; stale[t] <= 0; end
         if (op == 10 & ins[8:7] == 2'b10) begin due[t] <= d; stale[t] <= 0; end
      end
   end
   unit #(.U(0), .DIV(DIV), .MID(MID), .SYNC(SYNC), .POLY(POLY0), .SEED(SEED0), .CTRL(CTRL), .TXC(TXC)) a
      (.clk(clk), .start(start), .now(now[15:0]), .pin({cross1, pins[1:0]}), .line(line0), .wr(st & address[11:8] == 4), .rd(ld & address[11:8] == 4),
       .addr(address[3:0]), .wd(d), .clear(taken0[3:0]), .flag(flag0), .q(q0));
   generate if (TWO) begin : g_two
   unit #(.U(1), .DIV(DIV1), .MID(MID1), .SYNC(SYNC), .POLY(POLY1), .SEED(SEED1), .CTRL(CTRL), .TXC(TXC), .PHASE(PHASE)) b
      (.clk(clk), .start(start), .now(now[15:0]), .pin({pins[1:0], cross0}), .line(line1), .wr(st & address[11:8] == 5), .rd(ld & address[11:8] == 5),
       .addr(address[3:0]), .wd(d), .clear(taken1[3:0]), .flag(flag1), .q(q1));
   end else begin : g_one
      assign line1 = 0; assign flag1 = 0; assign q1 = 0;
   end endgenerate
endmodule
