// Module    : dp83848_tb
// Purpose   : test of dp83848_model with a station written for it. Seven copies of model and station run side by side:
//             FAULT 0 does every check and must fail none, FAULT 1 to 6 do the ordinary use and must each fail one.
// Interface : none. Run: iverilog -g2012 -o tb.vvp dp83848_model.sv dp83848_tb.sv && vvp tb.vvp
// Latency   : under a minute. The model prints each broken rule; in FAULT 0 they are all broken on purpose.

`timescale 1ns / 1ps

module dp83848_rig #(
   parameter integer FAULT = 0
) (
   output reg     done,
   output integer checks,
   output integer failed
);

   localparam real SEC  = 200000.0;   // a second of the negotiation: 200 us
   localparam real HALF = 200.0;      // MDC at 2.5 MHz

   logic        x1 = 1'b0, x1_on = 1'b1;
   logic        rst_n = 1'b0, mdc = 1'b0, tx_en = 1'b0, partner_on = 1'b0;
   logic        st_oe = 1'b0, st_o = 1'b1;
   logic [15:0] partner = 16'h01E1;
   logic [4:0]  strap = 5'd1, addr = 5'd1;
   wire         mdio;
   wire  [15:0] sent;
   wire         sent_valid, link;
   wire integer errors;

   integer      seen_errors = 0;
   real         t_rise = 0.0, delay_min = 1.0e9, delay_max = 0.0;
   logic        drive_ta1 = 1'b0, drive_data = 1'b0, idle_after = 1'b1;

   pullup (mdio);
   assign mdio = st_oe ? st_o : 1'bz;

   always #20 if (x1_on || x1) x1 = ~x1;

   dp83848_model #(.SECOND_NS(SEC), .FAULT(FAULT)) u_phy (
      .x1(x1), .rst_n(rst_n), .mdc(mdc), .mdio(mdio), .tx_en(tx_en), .strap_i(strap),
      .partner_on_i(partner_on), .partner_i(partner), .sent_o(sent), .sent_valid_o(sent_valid), .link_o(link),
      .errors_o(errors)
   );

   // when the PHY moves MDIO, counted from the rise of MDC
   always @(posedge mdc) t_rise = $realtime;
   always @(mdio) begin
      if (!st_oe && t_rise > 0.0 && $realtime - t_rise < 150.0) begin
         if ($realtime - t_rise < delay_min) delay_min = $realtime - t_rise;
         if ($realtime - t_rise > delay_max) delay_max = $realtime - t_rise;
      end
   end

   // ------------------------------------------------------------------------------------------------------- checks
   task chk(input logic ok, input string what);
      checks = checks + 1;
      if (ok !== 1'b1) begin
         failed = failed + 1;
         if (FAULT == 0 || failed == 1) $display("%s FAULT %0d at %0.0f ns: %s", FAULT == 0 ? "FAIL" : "seen",
                                                 FAULT, $realtime, what);
      end
   endtask

   task chk_errors(input integer more, input string what);
      chk(errors == seen_errors + more,
          $sformatf("%s: errors_o rose by %0d, not %0d", what, errors - seen_errors, more));
      seen_errors = errors;
   endtask

   // ------------------------------------------------------------------------------------------------------ station
   task mbit(input logic oe, input logic value, output logic got);
      st_oe = oe;
      st_o  = value;
      #(HALF);
      got = mdio;
      mdc = 1'b1;
      #(HALF);
      mdc = 1'b0;
   endtask

   task send(input integer n, input logic [31:0] value);
      logic got;
      for (int i = n - 1; i >= 0; i--) mbit(1'b1, value[i], got);
   endtask

   task preamble(input integer n);
      logic got;
      repeat (n) mbit(1'b1, 1'b1, got);
   endtask

   task zero;                                   // one 0: whatever ones the PHY had counted are forgotten
      send(1, 32'd0);
   endtask

   task raw_read(input logic [1:0] start, input logic [1:0] opcode, input logic [4:0] phy, input logic [4:0] regn,
                 input integer pre, output logic [15:0] value, output logic answered);
      logic got, ta2;
      preamble(pre);
      send(2, start);
      send(2, opcode);
      send(5, phy);
      send(5, regn);
      mbit(drive_ta1, 1'b1, got);
      mbit(drive_data, 1'b1, ta2);
      for (int i = 15; i >= 0; i--) begin
         mbit(drive_data, 1'b1, got);
         value[i] = got;
      end
      st_oe    = 1'b0;
      answered = (ta2 === 1'b0);
      if (idle_after) mbit(1'b0, 1'b1, got);
   endtask

   task raw_write(input logic [4:0] phy, input logic [4:0] regn, input logic [1:0] ta, input logic [15:0] value);
      logic got;
      preamble(32);
      send(4, 4'b0101);
      send(5, phy);
      send(5, regn);
      send(2, ta);
      send(16, value);
      mbit(1'b0, 1'b1, got);
   endtask

   task wr(input logic [4:0] regn, input logic [15:0] value);
      raw_write(addr, regn, 2'b10, value);
   endtask

   task rd(input logic [4:0] regn, output logic [15:0] value);
      logic answered;
      raw_read(2'b01, 2'b10, addr, regn, 32, value, answered);
      chk(answered, $sformatf("no answer to a read of register %0d", regn));
   endtask

   task chk_reg(input logic [4:0] regn, input logic [15:0] want, input string what);
      logic [15:0] value;
      rd(regn, value);
      chk(value === want, $sformatf("%s: register %0d is %h, not %h", what, regn, value, want));
   endtask

   task chk_answer(input logic [4:0] phy, input integer pre, input logic want, input string what);
      logic [15:0] value;
      logic        answered;
      raw_read(2'b01, 2'b10, phy, 5'd2, pre, value, answered);
      chk(answered === want && value === (want ? 16'h2000 : 16'hFFFF),
          $sformatf("%s: answered %b with %h", what, answered, value));
   endtask

   task reset_phy(input real low_ns);
      rst_n = 1'b0;
      #(low_ns);
      rst_n = 1'b1;
      #5000;
   endtask

   task wait_valid(input logic level, input real seconds, input string what);
      real t0;
      t0 = $realtime;
      while (sent_valid !== level && $realtime - t0 < seconds * SEC) #100;
      chk(sent_valid === level, {what, ": sent_valid_o did not get there"});
   endtask

   task wait_link(input logic level, input real seconds, input string what);
      real t0;
      t0 = $realtime;
      while (link !== level && $realtime - t0 < seconds * SEC) #100;
      chk(link === level, {what, ": link_o did not get there"});
   endtask

   task restart;
      wr(0, 16'h3300);
   endtask

   // ---------------------------------------------------------------------------------- ordinary use, every FAULT
   task ordinary_use;
      logic [15:0] want;
      // every register after a reset, nobody on the cable
      for (int r = 0; r < 32; r++) begin
         case (r)
            0: want = 16'h3100;
            1: want = 16'h7849;
            2: want = 16'h2000;
            3: want = 16'h5C90;
            4: want = 16'h01E1;
            6: want = 16'h0004;
            7: want = 16'h2001;
            22: want = 16'h0100;
            23: want = 16'h0001;
            25: want = 16'h8001;
            26: want = 16'h0804;
            29: want = 16'h6011;
            default: want = 16'h0000;
         endcase
         chk_reg(r, want, "after a reset");
      end
      wr(4, 16'hFFFF);
      chk_reg(4, 16'hBDFF, "bits 14 and 9 of register 4");
      wr(4, 16'h0141);
      chk_reg(4, 16'h0141, "write of register 4");
      wr(4, 16'h01E1);
      chk_errors(0, "ordinary reads and writes");

      // a partner with everything
      partner_on = 1'b1;
      wait_valid(1'b1, 8.0, "first negotiation");
      chk(link === 1'b1 && sent === 16'h01E1, "first negotiation: link and word sent");
      chk_reg(5, 16'h41E1, "word of the partner");
      chk_reg(16, 16'h0715, "PHYSTS, 100 full, page received");
      chk_reg(6, 16'h0007, "ANER, first read");
      chk_reg(16, 16'h0615, "PHYSTS after ANER was read");
      chk_reg(6, 16'h0005, "ANER, page received was cleared");
      chk_reg(1, 16'h7869, "first read of BMSR after the link came up");
      chk_reg(1, 16'h786D, "second read of BMSR");

      // a write alone changes nothing on the wire; a restart does
      wr(4, 16'h0141);
      #(SEC);
      chk(sent_valid === 1'b1 && sent === 16'h01E1 && link === 1'b1, "register 4 written, no restart");
      restart();
      chk(sent_valid === 1'b0 && link === 1'b0, "restart: link down and nothing sent yet");
      wait_valid(1'b1, 8.0, "after the restart");
      chk(sent === 16'h0141, $sformatf("after the restart the partner got %h, not 0141", sent));
      chk(link === 1'b1, "after the restart: link");
      chk_reg(5, 16'h41E1, "word of the partner after the restart");
      wr(4, 16'h01E1);
      restart();
      wait_valid(1'b1, 8.0, "restart back to all abilities");

      // the latched link bit
      chk_reg(1, 16'h7869, "latched link, first read");
      chk_reg(1, 16'h786D, "latched link, second read");
      partner_on = 1'b0;
      #10;
      chk(link === 1'b0 && sent_valid === 1'b0, "cable pulled");
      chk_reg(16, 16'h0100, "PHYSTS without a link");
      partner_on = 1'b1;
      wait_valid(1'b1, 8.0, "cable back");
      chk_reg(1, 16'h7869, "after a loss the link bit reads 0 once");
      chk_reg(1, 16'h786D, "then the present state");

      // no common ability
      wr(4, 16'h0181);
      partner = 16'h0021;
      restart();
      wait_valid(1'b1, 8.0, "no common ability");
      chk(link === 1'b0 && sent === 16'h0181, "no common ability: no link, word sent");
      chk_reg(5, 16'h4021, "no common ability: word of the partner");
      chk_reg(1, 16'h7849, "no common ability: not complete");
      wait_valid(1'b0, 3.0, "no common ability: starts again");
      wait_valid(1'b1, 8.0, "no common ability: second attempt");
      chk(link === 1'b0, "no common ability: still no link");

      // no partner
      partner_on = 1'b0;
      partner    = 16'h01E1;
      reset_phy(2000);
      #(20.0 * SEC);
      chk(sent_valid === 1'b0 && link === 1'b0, "no partner: nothing ends");
      chk_reg(5, 16'h0000, "no partner: register 5");
      chk_reg(1, 16'h7849, "no partner: register 1");
      chk_reg(6, 16'h0004, "no partner: register 6");
      chk_errors(0, "ordinary use");
   endtask

   // --------------------------------------------------------------------------------- the rest, only for FAULT 0
   task address_and_preamble;
      logic [15:0] value;
      logic        answered;
      chk_answer(5'd2, 32, 1'b0, "another address");
      chk_answer(5'd0, 32, 1'b0, "address 0");
      raw_write(5'd2, 5'd4, 2'b10, 16'h0021);
      chk_reg(4, 16'h01E1, "write to another address");

      reset_phy(2000);
      chk_answer(addr, 0, 1'b0, "no preamble after a reset");
      zero();
      chk_answer(addr, 31, 1'b0, "31 ones");
      zero();
      chk_answer(addr, 32, 1'b1, "32 ones");
      chk_answer(addr, 0, 1'b1, "no preamble once synchronised, one idle bit");

      raw_read(2'b00, 2'b10, addr, 5'd2, 0, value, answered);
      chk(!answered, "wrong start");
      zero();
      chk_answer(addr, 0, 1'b0, "no preamble after a wrong start");
      zero();
      chk_answer(addr, 32, 1'b1, "preamble after a wrong start");

      raw_read(2'b01, 2'b11, addr, 5'd2, 0, value, answered);
      chk(!answered, "wrong opcode");
      zero();
      chk_answer(addr, 0, 1'b0, "no preamble after a wrong opcode");
      zero();
      chk_answer(addr, 32, 1'b1, "preamble after a wrong opcode");

      raw_write(addr, 5'd4, 2'b00, 16'h0021);
      zero();
      chk_answer(addr, 0, 1'b0, "no preamble after a wrong turnaround");
      zero();
      chk_reg(4, 16'h01E1, "write with a wrong turnaround");
      chk_errors(0, "address and preamble");
   endtask

   task break_rules;
      logic        got, answered;
      logic [15:0] value;

      reset_phy(500);
      chk_errors(1, "rule 1, short pulse");
      x1_on = 1'b0;
      reset_phy(2000);
      x1_on = 1'b1;
      #5000;
      chk_errors(1, "rule 1, no clock");

      rst_n = 1'b0;
      #2000;
      rst_n = 1'b1;
      #1000;
      chk_answer(addr, 0, 1'b0, "frame too early");
      chk_errors(1, "rule 2, after a hardware reset");
      #5000;
      wr(4, 16'h0141);
      wr(0, 16'h8000);
      chk_errors(1, "rule 7, software reset");
      chk_answer(addr, 0, 1'b0, "frame right after a software reset");
      chk_errors(1, "rule 2, after a software reset");
      #5000;
      chk_reg(0, 16'h3100, "register 0 after a software reset");
      chk_reg(4, 16'h01E1, "register 4 after a software reset");

      preamble(2);
      st_o = 1'b0;
      #(HALF - 5.0);
      st_o = 1'b1;
      #5;
      mdc = 1'b1;
      #(HALF);
      mdc = 1'b0;
      chk_errors(1, "rule 3, setup");
      st_o = 1'b1;
      #(HALF);
      mdc = 1'b1;
      #5;
      st_o = 1'b0;
      #(HALF - 5.0);
      mdc = 1'b0;
      chk_errors(1, "rule 3, hold");
      preamble(2);

      repeat (5) begin
         mdc = 1'b1;
         #10;
         mdc = 1'b0;
         #10;
      end
      #1000;
      chk_errors(1, "rule 4");

      drive_ta1 = 1'b1;
      raw_read(2'b01, 2'b10, addr, 5'd2, 32, value, answered);
      drive_ta1 = 1'b0;
      chk_errors(1, "rule 5, first turnaround bit driven");
      drive_data = 1'b1;
      raw_read(2'b01, 2'b10, addr, 5'd2, 32, value, answered);
      drive_data = 1'b0;
      chk_errors(1, "rule 5, driven against the PHY");
      preamble(32);
      mbit(1'b1, 1'bx, got);
      preamble(2);
      chk_errors(1, "rule 5, unknown");

      tx_en = 1'b1;
      #100;
      tx_en = 1'b0;
      chk_errors(1, "rule 6");

      wr(1, 16'h0000);
      chk_errors(1, "rule 7, register 1");
      wr(0, 16'h7100);
      chk_errors(1, "rule 7, loopback bit");
      wr(0, 16'h3100);

      idle_after = 1'b0;
      chk_answer(addr, 32, 1'b1, "frame without an idle bit after it");
      idle_after = 1'b1;
      chk_answer(addr, 0, 1'b0, "frame without an idle bit before it");
      chk_errors(1, "rule 8");
      chk_answer(addr, 32, 1'b1, "after the missing idle bit");
      chk_errors(0, "after the broken rules");
   endtask

   task other_behaviour;
      logic [15:0] value;

      delay_min = 1.0e9;
      delay_max = 0.0;
      chk_reg(3, 16'h5C90, "read for the delay");
      chk(delay_min > 29.9 && delay_max < 30.1,
          $sformatf("MDIO moves %0.3f to %0.3f ns after MDC", delay_min, delay_max));

      partner    = 16'h25E1;                    // remote fault and PAUSE
      partner_on = 1'b1;
      wr(4, 16'h05E1);
      restart();
      wait_valid(1'b1, 8.0, "remote fault");
      rd(1, value);
      chk(value[4] === 1'b1, "remote fault is latched");
      rd(1, value);
      chk(value[4] === 1'b0, "remote fault is cleared by the read");
      chk_reg(25, 16'hB001, "PAUSE in both directions");
      partner = 16'h01E1;
      wr(4, 16'h01E1);

      wr(0, 16'h3900);
      chk_errors(1, "rule 7, power down");
      #(8.0 * SEC);
      chk(link === 1'b0 && sent_valid === 1'b0, "power down: no link");
      chk_reg(0, 16'h3900, "power down: registers answer");
      wr(0, 16'h3100);
      wait_link(1'b1, 8.0, "out of power down");

      wr(0, 16'h2100);
      chk(link === 1'b0, "forced speed: link goes down first");
      wait_link(1'b1, 8.0, "forced 100 full");
      rd(16, value);
      chk((value & 16'h0017) === 16'h0005, $sformatf("forced 100 full: PHYSTS %h", value));
      wr(0, 16'h2300);
      chk(link === 1'b1, "restart is ignored without negotiation");
      chk_reg(0, 16'h2100, "bit 9 without negotiation");
      wr(0, 16'h0000);
      wait_link(1'b1, 8.0, "forced 10 half");
      rd(16, value);
      chk((value & 16'h0017) === 16'h0003, $sformatf("forced 10 half: PHYSTS %h", value));
      wr(0, 16'h3100);
      wait_link(1'b1, 8.0, "negotiation again");

      strap = 5'd7;
      reset_phy(2000);
      chk_answer(5'd1, 32, 1'b0, "old address");
      addr = 5'd7;
      chk_reg(25, 16'h8007, "strapped address 7");
      strap = 5'd0;
      addr  = 5'd0;
      reset_phy(2000);
      chk_reg(25, 16'h8000, "strapped address 0");
      chk_reg(0, 16'h3500, "address 0 isolates");
      chk_errors(0, "other behaviour");
   endtask

   initial begin
      done   = 1'b0;
      checks = 0;
      failed = 0;
      #2000;
      rst_n = 1'b1;
      if (FAULT == 0) begin
         #4000;                                  // more than 3 us after the reset, less than 167 ms after X1
         chk_answer(addr, 32, 1'b0, "frame before 167 ms");
         chk_errors(1, "rule 2, after power up");
      end
      #(40000.0 - $realtime);
      ordinary_use();
      if (FAULT == 0) begin
         address_and_preamble();
         break_rules();
         other_behaviour();
      end
      x1_on = 1'b0;
      done  = 1'b1;
   end

endmodule

module dp83848_tb;

   wire [6:0]   done;
   wire integer checks [0:6];
   wire integer failed [0:6];
   integer      bad = 0;

   for (genvar f = 0; f < 7; f++) begin : g_rig
      dp83848_rig #(.FAULT(f)) u_rig (.done(done[f]), .checks(checks[f]), .failed(failed[f]));
   end

   initial begin
      fork
         wait (&done);
         #1.0e9;
      join_any
      for (int f = 0; f < 7; f++) begin
         $display("FAULT %0d: %0d checks, %0d failed%s", f, checks[f], failed[f],
                  done[f] === 1'b1 ? "" : ", NOT ENDED");
         if (done[f] !== 1'b1 || (f == 0 && failed[f] != 0) || (f != 0 && failed[f] == 0)) bad = bad + 1;
      end
      if (bad == 0) $display("PASS");
      else $display("FAIL");
      $finish;
   end

endmodule
