// ----------------------------------------------------------------------------
// Module    : lu_fabric
// Purpose   : eFPGA of a line unit (spec, section 10). Its structure comes from the study in prototype/fabric_study.
// Interface : en_i = 0 holds its flip-flops and its outputs at 0. The configuration follows the rules of cfg_word.
// Latency   : chosen by the program: from the same clock to one clock more per flip-flop in the path.
// ----------------------------------------------------------------------------
module lu_fabric #(
   parameter int unsigned N_LUT = 16,
   parameter int unsigned N_CFG = 35               // configuration words
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      en_i,
   input  quartet_pkg::fab_in_t      in_i,
   output quartet_pkg::fab_out_t     out_o,
   input  logic [N_CFG-1:0]          cfg_we_i,     // one bit per word, straight from flip-flops
   input  logic [15:0]               cfg_data_i
);

   // TODO: not written yet. The outputs are idle.
   assign out_o = '0;

endmodule
