// ----------------------------------------------------------------------------
// One real run of the two copies, from reset, in Icarus. The host loads both through its pins, and then isolation.sv says in every
// clock whether the assumptions and all the rows hold. It shows that the assumptions do not contradict each other while all the
// interesting things happen at once. It proves nothing else.
//
// Group 1 of cluster 0: thread 1, line unit 0, the blocks 2 and 3 of data memory, and the pins uio0, uo0 (threads) and uo1 (line 0).
// The other threads are of the groups 0, 2 and 3, have other programs in each copy, and try to disturb group 1.
// ----------------------------------------------------------------------------
module witness;
   parameter int N = 1;

   logic        clk = 1'b0;
   logic        rst_n = 1'b0;
   logic        idle = 1'b0;
   logic [12:0] pins = '0;
   logic [2:0]  spi_a = 3'b001;                    // data, clock, select
   logic [2:0]  spi_b = 3'b001;

   isolation #(.N(N)) dut (.clk(clk), .rst_n(rst_n), .step(1'b0), .any_g(2'd1), .any_k(1'b0), .any_idle(idle), .without(4'd15), .pins(pins),
                           .spi_a(spi_a), .spi_b(spi_b));

   always #5 clk = !clk;

   localparam int HALF = 4;                        // clocks of half a period of the clock of the host

   // One word to each copy at the same time
   task automatic word(input logic [15:0] a, input logic [15:0] b);
      for (int i = 15; i >= 0; i--) begin
         spi_a = {a[i], 2'b00};
         spi_b = {b[i], 2'b00};
         repeat (HALF) @(negedge clk);
         spi_a[1] = 1'b1;
         spi_b[1] = 1'b1;
         repeat (HALF) @(negedge clk);
      end
   endtask

   task automatic start(input logic [11:0] addr);
      spi_a = 3'b000;
      spi_b = 3'b000;
      repeat (HALF) @(negedge clk);
      word({4'h8, addr}, {4'h8, addr});
   endtask

   task automatic stop;
      spi_a[1] = 1'b0;
      spi_b[1] = 1'b0;
      repeat (HALF) @(negedge clk);
      spi_a = 3'b001;
      spi_b = 3'b001;
      repeat (2 * HALF) @(negedge clk);
   endtask

   task automatic write(input logic [11:0] addr, input logic [15:0] a, input logic [15:0] b);
      start(addr);
      word(a, b);
      stop();
   endtask

   task automatic chip(input logic [11:0] addr, input logic [15:0] data);
      spi_a = 3'b000;
      spi_b = 3'b000;
      repeat (HALF) @(negedge clk);
      word({4'hF, addr}, {4'hF, addr});
      word(data, data);
      stop();
   endtask

   // ---- What is counted once the threads run ----
   logic counting = 1'b0;
   int   clocks = 0, broken = 0, stores = 0, waits = 0, timed = 0, sent = 0, edges = 0, attacks = 0, different = 0;
   logic line_q;

   always @(negedge clk) begin
      if (counting) begin
         clocks <= clocks + 1;
         if (!dut.assumptions || !(&dut.rows) || !(&dut.same_write) || !(&dut.same_out)) begin
            broken <= broken + 1;
            if (broken == 0) begin
               $display("clock %0d: assumptions %b, rows %b", clocks, dut.holds, dut.rows);
            end
         end
         if (dut.turn == 2'd1) begin
            stores <= stores + int'(dut.a.u_core.g_cluster[0].u_cluster.data_we);
            waits  <= waits + int'(dut.a.u_core.g_cluster[0].u_cluster.flag_take && (dut.a.u_core.g_cluster[0].u_cluster.flag_seen != 0));
         end else begin
            attacks   <= attacks + int'(dut.a.u_core.g_cluster[0].u_cluster.deny_bus || dut.a.u_core.g_cluster[0].u_cluster.deny_flag
                                        || dut.a.u_core.g_cluster[0].u_cluster.deny_now_i);
            different <= different + int'(dut.x_instr[0][0] != dut.x_instr[1][0]);
         end
         timed  <= timed + int'(dut.a.u_core.g_cluster[0].u_cluster.timed_fire_o[1]);
         sent   <= sent + int'(dut.a.u_core.g_cluster[0].u_cluster.g_lu[0].u_lu.tx_act);
         line_q <= dut.uo_out[0][1];
         edges  <= edges + int'(line_q !== dut.uo_out[0][1]);
      end
   end

   task automatic report(input string name);
      counting = 1'b0;
      $display("%s: %0d clocks, %0d with something false. Group 1: %0d st, %0d waite that found a flag, %0d timed actions, %0d clocks sending, %0d edges of the line. Others: %0d denied attempts, %0d clocks with different instructions",
               name, clocks, broken, stores, waits, timed, sent, edges, attacks, different);
      if (clocks < 40 || broken != 0 || stores == 0 || waits == 0 || timed < 4 || sent == 0 || edges < 4 || attacks == 0 || different == 0) begin
         $display("WITNESS FAILED");
         $finish;
      end
   endtask

   initial begin
      repeat (4) @(negedge clk);
      rst_n = 1'b1;
      repeat (4) @(negedge clk);

      // The same in both: groups, pins, line unit 0 and the program of thread 1
      write(12'h601, 16'h09E4, 16'h09E4);          // threads 0 to 3: groups 0 to 3. Line units 0, 1: groups 1, 2. No open mailbox
      write(12'h602, 16'hFA50, 16'hFA50);          // blocks 2 and 3: group 1
      chip(12'h010, 16'h0001);                     // uio0: group 1, enable by the thread
      chip(12'h018, 16'h0081);                     // uo0: group 1, the threads
      chip(12'h019, 16'h0089);                     // uo1: group 1, line 0 of line unit 0
      chip(12'h01A, 16'h0080);                     // uo4: group 0
      start(12'h440);                              // element 0 passes tx_bit
      word(16'hAAAA, 16'hAAAA);
      word(16'h0002, 16'h0002);
      stop();
      write(12'h460, 16'h0001, 16'h0001);          // COMB
      write(12'h462, 16'h0001, 16'h0001);          // line 0 = element 0
      write(12'h406, 16'd4, 16'd4);                // DIV
      write(12'h401, 16'h0007, 16'h0007);          // TXC: 8 bits
      write(12'h405, 16'h0081, 16'h0081);          // CTRL: TXEN, FABEN
      start(12'h900);
      word(16'h1055, 16'h1055);                    //       ldi   r0, 0x55
      word(16'h1228, 16'h1228);                    //       ldi   r1, 40
      word(16'hA280, 16'hA280);                    //       sync  r1
      word(16'hC183, 16'hC183);                    // loop: st    r0, [3]
      word(16'hC1C0, 16'hC1C0);                    //       st    r0, [LU.TXD]
      word(16'hF301, 16'hF301);                    //       waite LU.TXE
      word(16'h88E0, 16'h88E0);                    //       hi    uo0, t
      word(16'hA200, 16'hA200);                    //       waitt r1
      word(16'h8860, 16'h8860);                    //       lo    uo0, t
      word(16'h80C0, 16'h80C0);                    //       hi    uio0
      word(16'hA200, 16'hA200);                    //       waitt r1
      word(16'hB583, 16'hB583);                    //       ld    r2, [3]
      word(16'h8040, 16'h8040);                    //       lo    uio0
      word(16'h41F6, 16'h41F6);                    //       jmp   loop
      stop();

      // Different in each copy: the three other threads
      start(12'h800);                              // thread 0. a: attacks memory, line unit and mailbox. b: counts
      word(16'h1100, 16'h2001);                    // a: ldih  r0, 1          b: addi  r0, 1
      word(16'hC203, 16'h3208);                    // a: st    r1, [r0+3]     b: mov   r1, r0
      word(16'hC3C0, 16'h0201);                    // a: st    r1, [LU.TXD]   b: notify 1
      word(16'h010C, 16'h41FD);                    // a: signal PAIR          b: jmp
      word(16'h88D0, 16'h0000);                    // a: hi    uo0
      word(16'hF301, 16'h0000);                    // a: waite LU.TXE
      word(16'h41FA, 16'h0000);                    // a: jmp   thread 0
      stop();
      start(12'hA00);                              // thread 2. a: waits for ever  b: timed actions on the pin of group 1
      word(16'hF003, 16'h1207);
      word(16'h41FF, 16'hA280);
      word(16'h0000, 16'h88E0);
      word(16'h0000, 16'hA200);
      word(16'h0000, 16'h41FE);
      stop();
      start(12'hB00);                              // thread 3. a: reads RXD of line unit 0  b: illegal instructions
      word(16'hB1D2, 16'h0F00);
      word(16'h41FF, 16'h41FF);
      stop();

      write(12'h600, 16'h000F, 16'h0006);          // RUN: a runs the four threads, b only 1 and 2
      idle     = 1'b1;
      counting = 1'b1;
      repeat (400) begin
         @(negedge clk);
         pins = $random;
      end
      report("the host does nothing");

      // Now the host of a loads the memory of the others, stops them and starts them. The one of b reads.
      idle     = 1'b0;
      {clocks, stores, waits, timed, sent, edges, attacks, different} = '0;
      counting = 1'b1;
      spi_a = 3'b000;
      spi_b = 3'b000;
      repeat (HALF) @(negedge clk);
      word(16'h8000, 16'h0100);                    // a: writes 0x000, b: reads 0x100
      word(16'h1234, 16'h0000);
      word(16'h5678, 16'h0000);
      stop();
      spi_a = 3'b000;
      spi_b = 3'b000;
      repeat (HALF) @(negedge clk);
      word(16'h8600, 16'h8501);                    // a: RUN, b: TXC of line unit 1
      word(16'h0002, 16'h0123);
      stop();
      report("the host works for the others");
      $display("WITNESS PASSED");
      $finish;
   end
endmodule
