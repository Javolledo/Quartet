// ----------------------------------------------------------------------------
// Module    : lu
// Purpose   : line unit: turns words into bits and bits into words, through its eFPGA (spec, section 9).
// Interface : registers behind we_i, re_i, addr_i, wdata_i, rdata_o. raise_o and the errors are high in the clock of the event.
// Latency   : rdata_o answers in the same clock as addr_i. A write counts from the next clock, except the configuration of the
//             eFPGA.
// ----------------------------------------------------------------------------
module lu #(
   parameter int unsigned N_LUT = 16,
   parameter int unsigned N_CFG = 35               // configuration words of the eFPGA
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      we_i,
   input  logic                      re_i,         // read by the host or by a thread of the group of the unit
   input  logic [7:0]                addr_i,
   input  logic [15:0]               wdata_i,
   output logic [15:0]               rdata_o,
   input  logic [15:0]               time_i,       // TIME[15:0]
   input  logic [quartet_pkg::N_IN-1:0] pin_i,     // after the synchroniser
   input  logic [1:0]                other_line_i, // lines 3 and 2 of the other line unit, one clock late
   output logic [quartet_pkg::N_LINE-1:0] line_o,  // straight from the eFPGA, for the pin matrix
   output logic [1:0]                line_late_o,  // lines 3 and 2, one clock late
   output logic [3:0]                raise_o,      // EV1, EV0, RXF, TXE
   output logic                      rxd_read_o,   // re_i of RXD
   output logic                      overrun_o,    // a word was received before RXD was read
   output logic                      lost_word_o,  // a word was written that could not be taken
   output logic                      underrun_o    // no next word after one with MORE
);

   // TODO: not written yet. The outputs are idle.
   assign rdata_o     = '0;
   assign line_o      = '0;
   assign line_late_o = '0;
   assign raise_o     = '0;
   assign rxd_read_o  = 1'b0;
   assign overrun_o   = 1'b0;
   assign lost_word_o = 1'b0;
   assign underrun_o  = 1'b0;

endmodule
