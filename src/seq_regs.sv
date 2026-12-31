// ----------------------------------------------------------------------------
// Module    : seq_regs
// Purpose   : registers r0 to r7 of the four threads.
// Interface : a_o and b_o are two registers of the thread that executes. The write port belongs to the thread that
//             executed one clock before, so the data of a load has time to arrive.
// Latency   : a write of clock c + 1 finishes the instruction of clock c, and the next instruction of the thread sees
//             it.
// ----------------------------------------------------------------------------
module seq_regs (
   input  logic        clk,
   input  logic        rst_n,
   input  logic [2:0]  a_sel_i,
   input  logic [2:0]  b_sel_i,
   output logic [15:0] a_o,
   output logic [15:0] b_o,
   input  logic        w_we_i,
   input  logic [2:0]  w_sel_i,
   input  logic [15:0] w_data_i
);

   localparam int unsigned N_REG = 8;

   // The registers walk with their thread: place 0 is the thread that executes, place k the one that executed k clocks
   // ago. They move one place every clock. Reading needs no choice of thread, and only one place of each register can
   // be written.
   logic [N_REG-1:0][15:0] place0_q, place1_q, place2_q, place3_q;
   logic [N_REG-1:0][15:0] written;                // place 1 after the write port

   always_comb begin : p_read
      a_o = '0;
      b_o = '0;
      for (int unsigned i = 0; i < N_REG; i++) begin
         a_o = a_o | (place0_q[i] & {16{a_sel_i == 3'(i)}});
         b_o = b_o | (place0_q[i] & {16{b_sel_i == 3'(i)}});
      end
   end

   for (genvar i = 0; i < N_REG; i++) begin : g_write
      assign written[i] = (w_we_i && (w_sel_i == 3'(i))) ? w_data_i : place1_q[i];
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         place0_q <= '0;
         place1_q <= '0;
         place2_q <= '0;
         place3_q <= '0;
      end else begin
         place1_q <= place0_q;
         place2_q <= written;
         place3_q <= place2_q;
         place0_q <= place3_q;
      end
   end

endmodule
