// ----------------------------------------------------------------------------
// Module    : cluster_regs
// Purpose   : system registers of a cluster: run bits, groups, interrupt mask and errors (spec, section 7).
// Interface : we_i writes wdata_i at waddr_i, and both keep their value in the two next clocks. rdata_o answers raddr_i in the
//             same clock.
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

   // TODO: not written yet. The outputs are idle.
   assign rdata_o            = '0;
   assign run_o              = '0;
   assign thread_group_o     = '0;
   assign lu_group_o         = '0;
   assign mail_open_o        = '0;
   assign block_group_o      = '0;
   assign flags_clear_o      = '0;
   assign mail_set_o         = '0;
   assign host_event_clear_o = '0;
   assign irq_err_en_o       = 1'b0;
   assign irq_o              = 1'b0;

endmodule
