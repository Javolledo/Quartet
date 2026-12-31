// ----------------------------------------------------------------------------
// Module    : cluster_bus
// Purpose   : gives each clock of the memories and registers of a cluster to a thread or to the host, and checks who
//             may write what (spec, sections 5, 6 and 12).
// Interface : a request of the thread that executes is always served at once. A request of the host is served in the
//             clock in which host_gnt_o is high: the program memory when nobody fetches, a write to a system register
//             at once, and the rest when the thread leaves the bus free. Reads answer one clock later, zero where there
//             is nothing to read.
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

   localparam int unsigned PAGE_LSB = 8;           // an address is a page and an offset inside it
   localparam int unsigned BLOCK_W  = $clog2(quartet_pkg::N_BLOCK);
   localparam int unsigned PORT_W   = 8;           // pins of PORT and PORTZ: uio[0] to uio[7]

   // The offsets of a line unit that take a write. All from LU_CFG up count as configuration words of the eFPGA.
   function automatic logic lu_writable(input logic [7:0] offset);
      case (offset)
         quartet_pkg::LU_TXD,   quartet_pkg::LU_TXC,   quartet_pkg::LU_CTRL,  quartet_pkg::LU_DIV,
         quartet_pkg::LU_SYNC,  quartet_pkg::LU_PSEL,  quartet_pkg::LU_CRCL,  quartet_pkg::LU_POLYL,
         quartet_pkg::LU_POLYH, quartet_pkg::LU_SEEDL, quartet_pkg::LU_SEEDH, quartet_pkg::LU_MID: lu_writable = 1'b1;
         default: lu_writable = offset >= quartet_pkg::LU_CFG;
      endcase
   endfunction

   // The host
   logic                      host_prog, host_sys_write, prog_free;

   // The bus
   quartet_pkg::bus_req_t     bus;                 // the access of this clock
   logic [3:0]                page;
   logic                      is_data, is_sys;
   logic [1:0]                is_lu;
   logic [1:0]                group;               // of the thread that executes
   logic [BLOCK_W-1:0]        data_block;          // block of data memory of the address
   logic                      data_allowed;
   logic [1:0]                lu_allowed;

   // Writes of the thread
   logic                      thread_write, is_port, is_portz;
   logic [PORT_W-1:0]         port_mask, port_level, port_enable;

   // The answer
   logic [15:0]               reg_rdata_q, reg_rdata_next;  // answer of a line unit or of a system register
   logic                      data_q;              // the address of the clock before was in the data memory
   logic                      host_prog_q;         // the host asked for the program memory in the clock before
   logic [15:0]               bus_rdata;

   // ---- Program memory: the fetch has it, unless the thread that would fetch is halted ----
   assign host_prog = host_req_i.valid &&
                      host_req_i.addr[quartet_pkg::ADDR_W-1:quartet_pkg::MEM_W] == quartet_pkg::SPACE_PROG;
   assign prog_free = !run_i[{~thread_i[1], thread_i[0]}];  // thread (TIME + 2) mod 4

   assign prog_en_o   = !prog_free || host_prog;
   assign prog_we_o   = prog_free && host_prog && host_req_i.write;
   assign prog_addr_o = prog_free ? host_req_i.addr[quartet_pkg::MEM_W-1:0] : fetch_addr_i;

   // ---- Who is served ----
   assign host_sys_write = host_req_i.valid && host_req_i.write &&
                           host_req_i.addr[quartet_pkg::ADDR_W-1:PAGE_LSB] == quartet_pkg::PAGE_SYS;
   assign sys_we_o       = host_sys_write;
   assign host_gnt_o     = host_prog ? prog_free : host_sys_write || (host_req_i.valid && !seq_req_i.valid);

   // The bus belongs to the thread if it asks for it. A request of the host that does not need the bus passes through
   // it without effect.
   assign bus = seq_req_i.valid ? seq_req_i : host_req_i;

   assign page    = bus.addr[quartet_pkg::ADDR_W-1:PAGE_LSB];
   assign is_data = bus.valid && bus.addr[quartet_pkg::ADDR_W-1:quartet_pkg::MEM_W] == quartet_pkg::SPACE_DATA;
   assign is_lu   = {bus.valid && page == quartet_pkg::PAGE_LU1, bus.valid && page == quartet_pkg::PAGE_LU0};
   assign is_sys  = bus.valid && page == quartet_pkg::PAGE_SYS;

   // ---- Permissions (spec, section 6). The host may do everything ----
   assign group        = thread_group_i[thread_i];
   assign data_block   = bus.addr[quartet_pkg::MEM_W-1:quartet_pkg::MEM_W-BLOCK_W];
   assign data_allowed = !seq_req_i.valid || block_group_i[data_block] == group;
   assign lu_allowed   = {!seq_req_i.valid || lu_group_i[1] == group, !seq_req_i.valid || lu_group_i[0] == group};

   assign data_en_o   = is_data && (!bus.write || data_allowed);
   assign data_we_o   = is_data && bus.write && data_allowed;
   assign data_addr_o = bus.addr[quartet_pkg::MEM_W-1:0];
   assign lu_we_o     = is_lu & lu_allowed & {quartet_pkg::N_LU{bus.write}};
   assign lu_re_o     = is_lu & lu_allowed & {quartet_pkg::N_LU{!bus.write}};
   assign reg_addr_o  = bus.addr[PAGE_LSB-1:0];
   assign wdata_o     = bus.data;

   // ---- PORT and PORTZ: a write of the thread that moves pins. The pin matrix checks who owns them ----
   assign thread_write = seq_req_i.valid && bus.write;
   assign is_port      = thread_write && is_sys && reg_addr_o == quartet_pkg::SYS_PORT;
   assign is_portz     = thread_write && is_sys && reg_addr_o == quartet_pkg::SYS_PORTZ;

   assign port_mask   = (is_port || is_portz) ? bus.data[2*PORT_W-1:PORT_W] : '0;
   assign port_level  = port_mask & (bus.data[PORT_W-1:0] | {PORT_W{is_portz}});  // released is level 1
   assign port_enable = port_mask & {PORT_W{is_port}};
   assign port_now_o  = {quartet_pkg::WORD_W'(port_mask), quartet_pkg::WORD_W'(port_level),
                         quartet_pkg::WORD_W'(port_enable)};

   // A thread may write its blocks, the registers of its line units that take a write, PORT and PORTZ. Nothing else.
   assign deny_o = thread_write && !((is_data && data_allowed) ||
                                     (|(is_lu & lu_allowed) && lu_writable(reg_addr_o)) || is_port || is_portz);

   // ---- The answer ----
   // Zero for the pages that are not registers, so that it can be joined with the data memory by an OR.
   assign reg_rdata_next = ({quartet_pkg::WORD_W{page == quartet_pkg::PAGE_LU0}} & lu_rdata_i[0]) |
                           ({quartet_pkg::WORD_W{page == quartet_pkg::PAGE_LU1}} & lu_rdata_i[1]) |
                           ({quartet_pkg::WORD_W{page == quartet_pkg::PAGE_SYS}} & sys_rdata_i);

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         reg_rdata_q <= '0;
         data_q      <= 1'b0;
         host_prog_q <= 1'b0;
      end else begin
         reg_rdata_q <= reg_rdata_next;
         data_q      <= is_data;
         host_prog_q <= host_prog;
      end
   end

   // The data of a memory arrives late in the clock: only two gates follow it.
   assign bus_rdata    = reg_rdata_q | ({quartet_pkg::WORD_W{data_q}} & data_rdata_i);
   assign seq_rdata_o  = bus_rdata;
   assign host_rdata_o = host_prog_q ? prog_rdata_i : bus_rdata;

endmodule
