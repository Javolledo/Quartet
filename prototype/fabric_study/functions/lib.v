// Signals that the line unit offers to a program of the LUT block (docs/spec.md, section 9), and the counter that some structures have in hardware.
`define FABRIC_INPUTS \
   input clk, rst_n, \
   input [3:0] pin,                             /* pins chosen by PSEL */ \
   input tx_bit, tx_end, tx_half, tx_act,       /* bit to send, last clock of the bit, before MID, a word is being sent */ \
   input rx_mid, rx_end,                        /* the receive bit timer is at MID, and at its end */ \
   input crc_msb, rx_hunt, rx_last,             /* bit 31 of the CRC, looking for the start pattern, the next bit completes the word */ \
   input [3:0] tag                              /* four bits that come with the word being sent */ \
   `PIN_Q_PORT

// pin_q: pins 0 and 1 one clock later, to look for edges. The block makes them itself. In a structure without them each one costs a LUT.
`ifdef NO_PIN_Q
 `define PIN_Q_PORT
 `define PIN_Q reg [1:0] pin_q; always @(posedge clk or negedge rst_n) if (!rst_n) pin_q <= 0; else pin_q <= pin[1:0];
`else
 `define PIN_Q_PORT , input [1:0] pin_q
 `define PIN_Q
`endif

// Counter of up to 4 bits. In a structure with hard counters this is one of them. In the others it becomes LUTs of BITS bits.
// en: count. clr: back to zero, and it needs en only if CLR_EN = 1. At LIMIT it stays (SAT = 1) or goes back to zero.
`ifdef HARD_COUNTER
(* blackbox *)
module lu_cnt #(parameter BITS = 4, LIMIT = 15, SAT = 0, CLR_EN = 0) (input clk, rst_n, en, clr, output [3:0] q, output tc);
endmodule
`define LU_CNT lu_cnt_soft
`else
 `define LU_CNT lu_cnt
`endif
module `LU_CNT #(parameter BITS = 4, LIMIT = 15, SAT = 0, CLR_EN = 0) (input clk, rst_n, en, clr, output [3:0] q, output tc);
   reg [BITS-1:0] c;
   localparam [BITS-1:0] TOP = LIMIT;
   assign q = {{4-BITS{1'b0}}, c}, tc = &(c | ~TOP);   // the count never passes LIMIT, so its ones are enough
   always @(posedge clk or negedge rst_n)
      if (!rst_n)                  c <= 0;
      else if (clr & (en | !CLR_EN)) c <= 0;
      else if (en)                 c <= !tc ? c + 1'b1 : SAT ? c : {BITS{1'b0}};
endmodule
