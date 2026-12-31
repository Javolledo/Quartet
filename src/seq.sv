// ----------------------------------------------------------------------------
// Module    : seq
// Purpose   : executes the instructions of the four threads of a cluster, one per clock (spec, sections 2 to 5).
// Interface : thread TIME mod 4 executes, thread (TIME + 2) mod 4 fetches. Everything with the word "now" belongs to the
//             thread that executes. bus_rdata_i answers bus_req_o one clock later.
// Latency   : an instruction executes two clocks after its fetch. A pin action leaves in the clock of the instruction.
// ----------------------------------------------------------------------------
module seq (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [15:0]               time_i,       // TIME[15:0]
   input  logic [15:0]               high_late_i,  // high half of TIME four clocks ago
   input  logic [3:0]                run_i,
   output logic [quartet_pkg::MEM_W-1:0] fetch_addr_o,
   input  logic [15:0]               fetch_data_i, // word of the address of the clock before
   input  logic [quartet_pkg::N_IN-1:0] pin_i,     // after the synchroniser
   input  logic [1:0]                line3_i,      // line 3 of line units 1 and 0, one clock late
   output quartet_pkg::act_now_t     act_now_o,    // action of the thread that executes
   output logic [3:0]                act_timed_fire_o,     // the pending action of thread t happens in this clock
   output logic [3:0][3:0]           act_timed_pin_o,
   output logic [3:0]                act_timed_level_o,
   output logic [3:0]                act_timed_enable_o,
   output quartet_pkg::bus_req_t     bus_req_o,
   input  logic [15:0]               bus_rdata_i,
   output logic                      flag_look_o,  // waite or teste executes
   output logic                      flag_line_o,  // bit h: looks at the flags of the line units
   output logic [7:0]                flag_mask_o,
   input  logic [7:0]                flag_seen_i,  // flags raised now, inside the mask
   output logic                      flag_take_o,  // it finishes: clear flag_seen_i
   output quartet_pkg::sig_kind_t    sig_kind_o,
   output logic [7:0]                sig_mask_o,
   output logic [3:0][quartet_pkg::MEM_W-1:0] pc_o,         // for PC0 to PC3
   output logic [3:0]                err_late_o,   // one bit per thread, in the clock of the error
   output logic [3:0]                err_lost_o,
   output logic [3:0]                err_illegal_o
);

   // TODO: not written yet. The outputs are idle.
   assign fetch_addr_o       = '0;
   assign act_now_o          = '0;
   assign act_timed_fire_o   = '0;
   assign act_timed_pin_o    = '0;
   assign act_timed_level_o  = '0;
   assign act_timed_enable_o = '0;
   assign bus_req_o          = '0;
   assign flag_look_o        = 1'b0;
   assign flag_line_o        = 1'b0;
   assign flag_mask_o        = '0;
   assign flag_take_o        = 1'b0;
   assign sig_kind_o         = quartet_pkg::SIG_NONE;
   assign sig_mask_o         = '0;
   assign pc_o               = '0;
   assign err_late_o         = '0;
   assign err_lost_o         = '0;
   assign err_illegal_o      = '0;

endmodule
