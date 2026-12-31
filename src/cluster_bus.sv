// ----------------------------------------------------------------------------
// Module    : cluster_bus
// Purpose   : gives each clock of the memories and registers of a cluster to a thread or to the host, and checks who may
//             write what (spec, sections 5, 6 and 12).
// Interface : a request of the thread that executes is always served at once. A request of the host is served in the clock in
//             which host_gnt_o is high: the program memory when nobody fetches, a write to a system register at once, and the
//             rest when the thread leaves the bus free. Reads answer one clock later, zero where there is nothing to read.
// Latency   : one clock.
// ----------------------------------------------------------------------------
module cluster_bus (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [1:0]                thread_i,     // thread that executes
   input  logic [3:0]                run_i,
   input  logic [3:0][1:0]           thread_group_i,
   input  logic [1:0][1:0]           lu_group_i,
   input  logic [quartet_pkg::N_BLOCK-1:0][1:0] block_group_i,
   // the thread that executes
   input  quartet_pkg::bus_req_t     seq_req_i,
   output logic [15:0]               seq_rdata_o,
   output quartet_pkg::act_now_t     port_now_o,   // writes to PORT and PORTZ, as a pin action
   output logic                      deny_o,       // the thread that executes tried to write what is not its own
   // the host
   input  quartet_pkg::bus_req_t     host_req_i,
   output logic                      host_gnt_o,
   output logic [15:0]               host_rdata_o,
   // program memory. Its data to write comes straight from the host
   input  logic [quartet_pkg::MEM_W-1:0] fetch_addr_i,
   output logic                      prog_en_o,
   output logic                      prog_we_o,
   output logic [quartet_pkg::MEM_W-1:0] prog_addr_o,
   input  logic [15:0]               prog_rdata_i,
   // data memory
   output logic                      data_en_o,
   output logic                      data_we_o,
   output logic [quartet_pkg::MEM_W-1:0] data_addr_o,
   input  logic [15:0]               data_rdata_i,
   // system registers. Only the host writes them, and their address and data to write come straight from it
   output logic                      sys_we_o,
   // line units, and reads of the system registers
   output logic [1:0]                lu_we_o,
   output logic [1:0]                lu_re_o,      // read by the host or by a thread of the group of the unit
   output logic [7:0]                reg_addr_o,   // offset inside the page
   input  logic [1:0][15:0]          lu_rdata_i,   // answer in the same clock as the address
   input  logic [15:0]               sys_rdata_i,  // answer in the same clock as the address
   output logic [15:0]               wdata_o       // to write in the data memory and in the line units
);

   // TODO: not written yet. The outputs are idle.
   assign seq_rdata_o  = '0;
   assign port_now_o   = '0;
   assign deny_o       = 1'b0;
   assign host_gnt_o   = 1'b0;
   assign host_rdata_o = '0;
   assign prog_en_o    = 1'b0;
   assign prog_we_o    = 1'b0;
   assign prog_addr_o  = fetch_addr_i;
   assign data_en_o    = 1'b0;
   assign data_we_o    = 1'b0;
   assign data_addr_o  = '0;
   assign sys_we_o     = 1'b0;
   assign lu_we_o      = '0;
   assign lu_re_o      = '0;
   assign reg_addr_o   = '0;
   assign wdata_o      = '0;

endmodule
