// ----------------------------------------------------------------------------
// Module    : cluster_regs
// Purpose   : system registers of a cluster: run bits, groups, interrupt mask and errors (spec, section 7).
// Interface : we_i writes wdata_i at waddr_i, and both keep their value in the two next clocks. rdata_o answers
//             raddr_i in the same clock.
// Latency   : a write counts from the next clock.
// ----------------------------------------------------------------------------
module cluster_regs (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      we_i,
   input  logic [7:0]                waddr_i,
   input  logic [15:0]               wdata_i,
   input  logic [7:0]                raddr_i,
   output logic [15:0]               rdata_o,
   // configuration
   output logic [3:0]                run_o,
   output logic [3:0][1:0]           thread_group_o,
   output logic [1:0][1:0]           lu_group_o,
   output logic [3:0]                mail_open_o,
   output logic [quartet_pkg::N_BLOCK-1:0][1:0] block_group_o,
   // state that can be read
   input  logic [quartet_pkg::TIME_W-1:0] time_i,
   input  logic [quartet_pkg::N_IN-1:0] pin_i,
   input  logic [15:0]               flags_i,      // line unit flags and mailbox
   input  logic [7:0]                host_event_i,
   input  logic [3:0][quartet_pkg::MEM_W-1:0] pc_i,
   // writes that belong to cluster_flags, high in the clock of the write
   output logic [15:0]               flags_clear_o,
   output logic [7:0]                mail_set_o,
   output logic [7:0]                host_event_clear_o,
   // errors, one bit per thread or per line unit
   input  logic [3:0]                err_late_i,
   input  logic [3:0]                err_lost_i,
   input  logic [3:0]                err_deny_i,
   input  logic [3:0]                err_illegal_i,
   input  logic [1:0]                err_overrun_i,
   input  logic [1:0]                err_lost_word_i,
   input  logic [1:0]                err_underrun_i,
   output logic                      irq_err_en_o, // IRQEN[8]
   output logic                      irq_o         // not registered: the host port joins and registers them
);

   localparam int unsigned N_ERR          = 4;     // errors of a thread
   localparam int unsigned ERR_W          = N_ERR * quartet_pkg::N_THREAD;
   localparam int unsigned ERR2_W         = 3 * quartet_pkg::N_LU;  // waive L-08: the three kinds of line unit error
   localparam int unsigned GROUP_LU_LSB   = 8;     // fields of GROUP
   localparam int unsigned GROUP_OPEN_LSB = 12;
   localparam int unsigned N_HEV          = 8;     // host events
   localparam int unsigned IRQ_ERR        = 8;     // bit of IRQEN for the errors, above one bit per host event
   localparam int unsigned IRQEN_W        = IRQ_ERR + 1;
   localparam int unsigned PC_SEL_W       = $clog2(quartet_pkg::N_THREAD);  // which of PC0 to PC3

   logic                             we_group, we_memgrp, we_irqen;
   logic                             we_group_q, we_memgrp_q, we_irqen_q;  // gates of the configuration bits
   logic [quartet_pkg::WORD_W-1:0]   group_word, memgrp_word;
   logic [IRQEN_W-1:0]               irqen;
   logic [quartet_pkg::N_THREAD-1:0] run_q;
   logic [ERR_W-1:0]                 err_q, err_raise, err_clear;
   logic [ERR2_W-1:0]                err2_q, err2_raise, err2_clear;
   logic [quartet_pkg::WORD_W-1:0]   time_low, time_high;
   logic                             read_pc;

   assign we_group  = we_i && waddr_i == quartet_pkg::SYS_GROUP;
   assign we_memgrp = we_i && waddr_i == quartet_pkg::SYS_MEMGRP;
   assign we_irqen  = we_i && waddr_i == quartet_pkg::SYS_IRQEN;

   // ---- Configuration: written one clock late, when the strobe comes from a flip-flop. The data is still there ----
   cfg_word #(
      .W(quartet_pkg::WORD_W)
   ) u_group (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_group_q),
      .data_i(wdata_i),
      .word_o(group_word)
   );

   cfg_word #(
      .W(quartet_pkg::WORD_W)
   ) u_memgrp (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_memgrp_q),
      .data_i(wdata_i),
      .word_o(memgrp_word)
   );

   cfg_word #(
      .W(IRQEN_W)
   ) u_irqen (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(we_irqen_q),
      .data_i(wdata_i[IRQEN_W-1:0]),
      .word_o(irqen)
   );

   assign thread_group_o = group_word[0 +: 2*quartet_pkg::N_THREAD];     // waive L-08: two bits per group
   assign lu_group_o     = group_word[GROUP_LU_LSB +: 2*quartet_pkg::N_LU];  // waive L-08: two bits per group
   assign mail_open_o    = group_word[GROUP_OPEN_LSB +: quartet_pkg::N_THREAD];
   assign block_group_o  = memgrp_word;
   assign run_o          = run_q;

   // ---- Errors. An error raised in the clock in which it is cleared stays ----
   always_comb begin : p_raise
      for (int t = 0; t < quartet_pkg::N_THREAD; t++) begin
         err_raise[N_ERR*t + quartet_pkg::ERR_LATE]    = err_late_i[t];
         err_raise[N_ERR*t + quartet_pkg::ERR_LOST]    = err_lost_i[t];
         err_raise[N_ERR*t + quartet_pkg::ERR_DENY]    = err_deny_i[t];
         err_raise[N_ERR*t + quartet_pkg::ERR_ILLEGAL] = err_illegal_i[t];
      end
   end

   assign err2_raise = {err_underrun_i, err_lost_word_i, err_overrun_i};
   assign err_clear  = (we_i && waddr_i == quartet_pkg::SYS_ERR) ? wdata_i : '0;
   assign err2_clear = (we_i && waddr_i == quartet_pkg::SYS_ERR2) ? wdata_i[ERR2_W-1:0] : '0;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         we_group_q  <= 1'b0;
         we_memgrp_q <= 1'b0;
         we_irqen_q  <= 1'b0;
         run_q       <= '0;
         err_q       <= '0;
         err2_q      <= '0;
      end else begin
         we_group_q  <= we_group;
         we_memgrp_q <= we_memgrp;
         we_irqen_q  <= we_irqen;
         if (we_i && waddr_i == quartet_pkg::SYS_RUN) begin
            run_q <= wdata_i[quartet_pkg::N_THREAD-1:0];
         end
         err_q  <= (err_q & ~err_clear) | err_raise;
         err2_q <= (err2_q & ~err2_clear) | err2_raise;
      end
   end

   // ---- Writes that cluster_flags performs ----
   assign flags_clear_o      = (we_i && waddr_i == quartet_pkg::SYS_FLAGS) ? wdata_i : '0;
   assign mail_set_o         = (we_i && waddr_i == quartet_pkg::SYS_MAIL) ? wdata_i[2*quartet_pkg::N_THREAD-1:0] : '0;
   assign host_event_clear_o = (we_i && waddr_i == quartet_pkg::SYS_HEV) ? wdata_i[N_HEV-1:0] : '0;

   // ---- Reads: every register that can be read, let through by its offset. The rest read 0 ----
   assign time_low  = time_i[quartet_pkg::WORD_W-1:0];
   assign time_high = time_i[quartet_pkg::TIME_W-1:quartet_pkg::WORD_W];
   assign read_pc   = (raddr_i >> PC_SEL_W) == (quartet_pkg::SYS_PC0 >> PC_SEL_W);  // PC0 to PC3

   assign rdata_o = ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_RUN}}   & quartet_pkg::WORD_W'(run_q)) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_FLAGS}} & flags_i) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_HEV}}   & quartet_pkg::WORD_W'(host_event_i)) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_ERR}}   & err_q) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_ERR2}}  & quartet_pkg::WORD_W'(err2_q)) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_TIMEL}} & time_low) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_TIMEH}} & time_high) |
                    ({quartet_pkg::WORD_W{raddr_i == quartet_pkg::SYS_PINS}}  & quartet_pkg::WORD_W'(pin_i)) |
                    ({quartet_pkg::WORD_W{read_pc}} & quartet_pkg::WORD_W'(pc_i[raddr_i[PC_SEL_W-1:0]]));

   // ---- Interrupt ----
   assign irq_err_en_o = irqen[IRQ_ERR];
   assign irq_o        = |(host_event_i & irqen[N_HEV-1:0]) || (irq_err_en_o && |{err_q, err2_q});

endmodule
