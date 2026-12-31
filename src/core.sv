// ----------------------------------------------------------------------------
// Module    : core
// Purpose   : joins the time base, the host port, the clusters and the pin matrix (spec, section 1). Only wiring.
// Interface : the inputs come from the synchronisers and the outputs go straight to the pins.
// Latency   : none of its own.
// ----------------------------------------------------------------------------
module core #(
   parameter int unsigned N_CLUSTER = 1,           // 1 or 2
   parameter int unsigned N_LUT     = 16           // LUTs of each eFPGA
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      host_cs_n_i,
   input  logic                      host_sck_i,
   input  logic                      host_mosi_i,
   output logic                      host_miso_o,
   output logic                      host_irq_o,
   input  logic [quartet_pkg::N_IN-1:0] pin_i,
   output logic [quartet_pkg::N_OUT-1:0] pin_level_o,
   output logic [quartet_pkg::N_OUT-1:0] pin_enable_o
);

   logic [quartet_pkg::TIME_W-1:0]   now;
   logic [15:0]                      high_late;

   quartet_pkg::bus_req_t            host_req;
   logic [N_CLUSTER-1:0]             host_sel, host_gnt, irq, irq_err_en;
   logic [N_CLUSTER-1:0][15:0]       host_rdata;
   logic                             pin_we;
   logic [3:0]                       pin_addr;
   logic [15:0]                      pin_data;

   logic [N_CLUSTER-1:0][3:0][1:0]   thread_group;
   logic [N_CLUSTER-1:0][1:0][1:0]   lu_group;
   logic [N_CLUSTER-1:0][15:0]       now_mask, now_level, now_enable;
   logic [N_CLUSTER-1:0]             deny_now;
   logic [N_CLUSTER-1:0][3:0]        timed_fire, timed_level, timed_enable, deny_timed;
   logic [N_CLUSTER-1:0][3:0][3:0]   timed_pin;
   logic [N_CLUSTER-1:0][7:0]        line;
   logic [N_CLUSTER-1:0][7:0]        other_set, open;

   timebase u_timebase (
      .clk(clk),
      .rst_n(rst_n),
      .time_o(now),
      .high_late_o(high_late)
   );

   host #(
      .N_CLUSTER(N_CLUSTER),
      .N_LUT(N_LUT)
   ) u_host (
      .clk(clk),
      .rst_n(rst_n),
      .cs_n_i(host_cs_n_i),
      .sck_i(host_sck_i),
      .mosi_i(host_mosi_i),
      .miso_o(host_miso_o),
      .irq_o(host_irq_o),
      .req_o(host_req),
      .req_sel_o(host_sel),
      .gnt_i(host_gnt),
      .rdata_i(host_rdata),
      .irq_i(irq),
      .irq_err_en_i(irq_err_en),
      .pin_we_o(pin_we),
      .pin_addr_o(pin_addr),
      .pin_data_o(pin_data)
   );

   for (genvar c = 0; c < N_CLUSTER; c++) begin : g_cluster
      quartet_pkg::bus_req_t         cluster_req;
      logic                          cluster_valid;
      quartet_pkg::act_now_t         act_now;
      logic [7:0]                    in_set, in_open;      // from the other cluster

      assign cluster_valid = host_req.valid && host_sel[c];
      assign cluster_req   = {cluster_valid, host_req.write, host_req.addr, host_req.data};

      if (N_CLUSTER == 2) begin : g_two
         assign in_set  = other_set[1-c];
         assign in_open = open[1-c];
      end else begin : g_one
         logic unused_link;
         assign in_set      = '0;
         assign in_open     = '0;
         assign unused_link = &{other_set, open, 1'b0};   // there is nobody at the other end
      end

      cluster #(
         .N_LUT(N_LUT)
      ) u_cluster (
         .clk(clk),
         .rst_n(rst_n),
         .time_i(now),
         .high_late_i(high_late),
         .pin_i(pin_i),
         .host_req_i(cluster_req),
         .host_gnt_o(host_gnt[c]),
         .host_rdata_o(host_rdata[c]),
         .irq_o(irq[c]),
         .irq_err_en_o(irq_err_en[c]),
         .thread_group_o(thread_group[c]),
         .lu_group_o(lu_group[c]),
         .act_now_o(act_now),
         .deny_now_i(deny_now[c]),
         .timed_fire_o(timed_fire[c]),
         .timed_pin_o(timed_pin[c]),
         .timed_level_o(timed_level[c]),
         .timed_enable_o(timed_enable[c]),
         .deny_timed_i(deny_timed[c]),
         .line_o(line[c]),
         .other_set_o(other_set[c]),
         .other_set_i(in_set),
         .open_o(open[c]),
         .other_open_i(in_open)
      );

      assign now_mask[c]   = act_now.mask;
      assign now_level[c]  = act_now.level;
      assign now_enable[c] = act_now.enable;
   end

   pins #(
      .N_CLUSTER(N_CLUSTER)
   ) u_pins (
      .clk(clk),
      .rst_n(rst_n),
      .thread_i(now[1:0]),
      .thread_group_i(thread_group),
      .now_mask_i(now_mask),
      .now_level_i(now_level),
      .now_enable_i(now_enable),
      .deny_now_o(deny_now),
      .timed_fire_i(timed_fire),
      .timed_pin_i(timed_pin),
      .timed_level_i(timed_level),
      .timed_enable_i(timed_enable),
      .deny_timed_o(deny_timed),
      .line_i(line),
      .lu_group_i(lu_group),
      .cfg_we_i(pin_we),
      .cfg_addr_i(pin_addr),
      .cfg_data_i(pin_data),
      .level_o(pin_level_o),
      .enable_o(pin_enable_o)
   );

endmodule
