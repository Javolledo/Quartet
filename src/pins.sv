// ----------------------------------------------------------------------------
// Module    : pins
// Purpose   : pin matrix: decides in every clock the level and the enable of each output (spec, section 11).
// Interface : for each cluster, one action of the thread that executes and up to four timed ones. cfg_we_i writes the
//             configuration word of one output. deny_*_o say, in the same clock, that a pin did not belong to the thread.
// Latency   : an action of clock c is on the output at the end of clock c.
// ----------------------------------------------------------------------------
module pins #(
   parameter int unsigned N_CLUSTER = 1
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [1:0]                thread_i,     // thread that executes, the same in every cluster
   input  logic [N_CLUSTER-1:0][3:0][1:0] thread_group_i,
   // action of the thread that executes, one bit per pin. Pins 14 and 15 do not exist
   input  logic [N_CLUSTER-1:0][15:0] now_mask_i,
   input  logic [N_CLUSTER-1:0][15:0] now_level_i,
   input  logic [N_CLUSTER-1:0][15:0] now_enable_i,
   output logic [N_CLUSTER-1:0]      deny_now_o,
   // timed actions, one per thread
   input  logic [N_CLUSTER-1:0][3:0] timed_fire_i,
   input  logic [N_CLUSTER-1:0][3:0][3:0] timed_pin_i,
   input  logic [N_CLUSTER-1:0][3:0] timed_level_i,
   input  logic [N_CLUSTER-1:0][3:0] timed_enable_i,
   output logic [N_CLUSTER-1:0][3:0] deny_timed_o,
   // lines of the line units: bit 4u + k is line k of line unit u
   input  logic [N_CLUSTER-1:0][7:0] line_i,
   input  logic [N_CLUSTER-1:0][1:0][1:0] lu_group_i,
   // configuration. Address and data keep their value in the two clocks after cfg_we_i
   input  logic                      cfg_we_i,
   input  logic [3:0]                cfg_addr_i,
   input  logic [15:0]               cfg_data_i,
   output logic [quartet_pkg::N_OUT-1:0] level_o,
   output logic [quartet_pkg::N_OUT-1:0] enable_o
);

   // TODO: not written yet. The outputs are idle.
   assign deny_now_o   = '0;
   assign deny_timed_o = '0;
   assign level_o      = '0;
   assign enable_o     = '0;

endmodule
