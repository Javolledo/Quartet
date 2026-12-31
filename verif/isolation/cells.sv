// ----------------------------------------------------------------------------
// The two library cells that src/tech instantiates in silicon. Everything else in the proof is src/ as it is.
// ----------------------------------------------------------------------------

// Configuration latch, open while GATE is 1. Yosys (async2sync) turns it into "open in this clock, or the value of the clock
// before", which is exact because src/ drives GATE from a flip-flop.
module sg13cmos5l_dlhrq_1 (
   input  logic D,
   input  logic GATE,
   input  logic RESET_B,
   output logic Q
);
   always_latch begin
      if (!RESET_B) begin
         Q = 1'b0;
      end else if (GATE) begin
         Q = D;
      end
   end
endmodule

// Memory of 1024 words. In the proof it has no content: a read may return anything, and isolation.sv says when both copies have
// to return the same. In the witness run (WITNESS) it is a real memory.
module RM_IHPSG13_1P_1024x16_c2_bm_bist (
   input  logic        A_CLK,
   input  logic        A_MEN,
   input  logic        A_WEN,
   input  logic        A_REN,
   input  logic [9:0]  A_ADDR,
   input  logic [15:0] A_DIN,
   input  logic        A_DLY,
   output logic [15:0] A_DOUT,
   input  logic [15:0] A_BM,
   input  logic        A_BIST_CLK,
   input  logic        A_BIST_EN,
   input  logic        A_BIST_MEN,
   input  logic        A_BIST_WEN,
   input  logic        A_BIST_REN,
   input  logic [9:0]  A_BIST_ADDR,
   input  logic [15:0] A_BIST_DIN,
   input  logic [15:0] A_BIST_BM
);
   logic [15:0] word;                              // what this clock reads

`ifdef WITNESS
   logic [15:0] mem [0:1023];

   assign word = mem[A_ADDR];

   always @(posedge A_CLK) begin
      if (A_MEN && A_WEN) begin
         mem[A_ADDR] <= A_DIN;
      end
   end
`else
   (* anyseq *) logic [15:0] any_word;

   assign word = any_word;
`endif

   always_ff @(posedge A_CLK) begin
      if (A_MEN && A_REN) begin
         A_DOUT <= word;
      end
   end
endmodule
