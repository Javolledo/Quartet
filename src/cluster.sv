// ----------------------------------------------------------------------------
// Module    : cluster
// Purpose   : joins four threads, their two memories and two line units (spec, section 1). Only wiring.
// Interface : one request port for the host, the actions of the threads and the lines for the pin matrix, and the signals to the
//             other cluster.
// Latency   : none of its own.
// ----------------------------------------------------------------------------
module cluster #(
   parameter int unsigned N_LUT = 16
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [quartet_pkg::TIME_W-1:0] time_i,
   input  logic [15:0]               high_late_i,
   input  logic [quartet_pkg::N_IN-1:0] pin_i,
   // host
   input  quartet_pkg::bus_req_t     host_req_i,
   output logic                      host_gnt_o,
   output logic [15:0]               host_rdata_o,
   output logic                      irq_o,
   output logic                      irq_err_en_o,
   // pin matrix
   output logic [3:0][1:0]           thread_group_o,
   output logic [1:0][1:0]           lu_group_o,
   output quartet_pkg::act_now_t     act_now_o,
   input  logic                      deny_now_i,
   output logic [3:0]                timed_fire_o,
   output logic [3:0][3:0]           timed_pin_o,
   output logic [3:0]                timed_level_o,
   output logic [3:0]                timed_enable_o,
   input  logic [3:0]                deny_timed_i,
   output logic [7:0]                line_o,
   // the other cluster
   output logic [7:0]                other_set_o,
   input  logic [7:0]                other_set_i,
   output logic [7:0]                open_o,
   input  logic [7:0]                other_open_i
);

   logic [1:0]                thread;              // the one that executes
   logic [3:0]                run;
   logic [3:0][1:0]           thread_group;
   logic [1:0][1:0]           lu_group;
   logic [3:0]                mail_open;
   logic [quartet_pkg::N_BLOCK-1:0][1:0] block_group;

   quartet_pkg::bus_req_t     seq_req;
   logic [15:0]               seq_rdata;
   quartet_pkg::act_now_t     seq_act, port_act;

   logic [quartet_pkg::MEM_W-1:0] fetch_addr, prog_addr, data_addr;
   logic [15:0]               prog_rdata, data_rdata;
   logic                      prog_en, prog_we, data_en, data_we;
   logic [1:0]                lu_we, lu_re;
   logic                      sys_we;
   logic [7:0]                reg_addr, sys_waddr;
   logic [1:0][15:0]          lu_rdata;
   logic [15:0]               sys_rdata, wdata, host_wdata;
   logic [3:0][quartet_pkg::MEM_W-1:0] pc;

   logic                      flag_look, flag_line, flag_take;
   logic [7:0]                flag_mask, flag_seen;
   quartet_pkg::sig_kind_t    sig_kind;
   logic [7:0]                sig_mask;
   logic [15:0]               flags, flags_clear;
   logic [7:0]                mail_set, host_event, host_event_clear;

   logic [1:0][3:0]           lu_raise;
   logic [1:0][1:0]           line_late;           // lines 3 and 2 of each line unit
   logic [1:0]                line3, rxd_read;

   logic [3:0]                err_late, err_lost, err_deny, err_illegal;
   logic [1:0]                err_overrun, err_lost_word, err_underrun;
   logic                      deny_bus, deny_flag;

   assign thread         = time_i[1:0];
   assign thread_group_o = thread_group;
   assign lu_group_o     = lu_group;
   assign sys_waddr      = host_req_i.addr[7:0];
   assign host_wdata     = host_req_i.data;
   assign line3          = {line_late[1][1], line_late[0][1]};
   assign act_now_o      = seq_act | port_act;     // one instruction per clock: at least one of them is zero

   // The errors of the thread that executes, and those of the timed actions, which can belong to any thread.
   always_comb begin : p_deny
      err_deny = deny_timed_i;
      if (deny_bus || deny_flag || deny_now_i) begin
         err_deny[thread] = 1'b1;
      end
   end

   seq u_seq (
      .clk(clk),
      .rst_n(rst_n),
      .time_i(time_i[15:0]),
      .high_late_i(high_late_i),
      .run_i(run),
      .fetch_addr_o(fetch_addr),
      .fetch_data_i(prog_rdata),
      .pin_i(pin_i),
      .line3_i(line3),
      .act_now_o(seq_act),
      .act_timed_fire_o(timed_fire_o),
      .act_timed_pin_o(timed_pin_o),
      .act_timed_level_o(timed_level_o),
      .act_timed_enable_o(timed_enable_o),
      .bus_req_o(seq_req),
      .bus_rdata_i(seq_rdata),
      .flag_look_o(flag_look),
      .flag_line_o(flag_line),
      .flag_mask_o(flag_mask),
      .flag_seen_i(flag_seen),
      .flag_take_o(flag_take),
      .sig_kind_o(sig_kind),
      .sig_mask_o(sig_mask),
      .pc_o(pc),
      .err_late_o(err_late),
      .err_lost_o(err_lost),
      .err_illegal_o(err_illegal)
   );

   cluster_bus u_bus (
      .clk(clk),
      .rst_n(rst_n),
      .thread_i(thread),
      .run_i(run),
      .thread_group_i(thread_group),
      .lu_group_i(lu_group),
      .block_group_i(block_group),
      .seq_req_i(seq_req),
      .seq_rdata_o(seq_rdata),
      .port_now_o(port_act),
      .deny_o(deny_bus),
      .host_req_i(host_req_i),
      .host_gnt_o(host_gnt_o),
      .host_rdata_o(host_rdata_o),
      .fetch_addr_i(fetch_addr),
      .prog_en_o(prog_en),
      .prog_we_o(prog_we),
      .prog_addr_o(prog_addr),
      .prog_rdata_i(prog_rdata),
      .data_en_o(data_en),
      .data_we_o(data_we),
      .data_addr_o(data_addr),
      .data_rdata_i(data_rdata),
      .sys_we_o(sys_we),
      .lu_we_o(lu_we),
      .lu_re_o(lu_re),
      .reg_addr_o(reg_addr),
      .lu_rdata_i(lu_rdata),
      .sys_rdata_i(sys_rdata),
      .wdata_o(wdata)
   );

   sram_1024x16 u_prog_mem (
      .clk(clk),
      .en_i(prog_en),
      .we_i(prog_we),
      .addr_i(prog_addr),
      .wdata_i(host_wdata),
      .rdata_o(prog_rdata)
   );

   sram_1024x16 u_data_mem (
      .clk(clk),
      .en_i(data_en),
      .we_i(data_we),
      .addr_i(data_addr),
      .wdata_i(wdata),
      .rdata_o(data_rdata)
   );

   cluster_regs u_regs (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(sys_we),
      .waddr_i(sys_waddr),
      .wdata_i(host_wdata),
      .raddr_i(reg_addr),
      .rdata_o(sys_rdata),
      .run_o(run),
      .thread_group_o(thread_group),
      .lu_group_o(lu_group),
      .mail_open_o(mail_open),
      .block_group_o(block_group),
      .time_i(time_i),
      .pin_i(pin_i),
      .flags_i(flags),
      .host_event_i(host_event),
      .pc_i(pc),
      .flags_clear_o(flags_clear),
      .mail_set_o(mail_set),
      .host_event_clear_o(host_event_clear),
      .err_late_i(err_late),
      .err_lost_i(err_lost),
      .err_deny_i(err_deny),
      .err_illegal_i(err_illegal),
      .err_overrun_i(err_overrun),
      .err_lost_word_i(err_lost_word),
      .err_underrun_i(err_underrun),
      .irq_err_en_o(irq_err_en_o),
      .irq_o(irq_o)
   );

   cluster_flags u_flags (
      .clk(clk),
      .rst_n(rst_n),
      .thread_i(thread),
      .thread_group_i(thread_group),
      .lu_group_i(lu_group),
      .mail_open_i(mail_open),
      .look_i(flag_look),
      .look_line_i(flag_line),
      .look_mask_i(flag_mask),
      .seen_o(flag_seen),
      .take_i(flag_take),
      .sig_kind_i(sig_kind),
      .sig_mask_i(sig_mask),
      .other_set_o(other_set_o),
      .other_set_i(other_set_i),
      .open_o(open_o),
      .other_open_i(other_open_i),
      .deny_o(deny_flag),
      .lu_raise_i(lu_raise),
      .rxd_read_i(rxd_read),
      .flags_clear_i(flags_clear),
      .mail_set_i(mail_set),
      .host_event_clear_i(host_event_clear),
      .host_event_o(host_event),
      .flags_o(flags)
   );

   for (genvar u = 0; u < quartet_pkg::N_LU; u++) begin : g_lu
      lu #(
         .N_LUT(N_LUT)
      ) u_lu (
         .clk(clk),
         .rst_n(rst_n),
         .we_i(lu_we[u]),
         .re_i(lu_re[u]),
         .addr_i(reg_addr),
         .wdata_i(wdata),
         .rdata_o(lu_rdata[u]),
         .time_i(time_i[15:0]),
         .pin_i(pin_i),
         .other_line_i(line_late[1-u]),
         .line_o(line_o[quartet_pkg::N_LINE*u +: quartet_pkg::N_LINE]),
         .line_late_o(line_late[u]),
         .raise_o(lu_raise[u]),
         .rxd_read_o(rxd_read[u]),
         .overrun_o(err_overrun[u]),
         .lost_word_o(err_lost_word[u]),
         .underrun_o(err_underrun[u])
      );
   end

endmodule
