// ----------------------------------------------------------------------------
// Module    : jtag_regs
// Purpose   : the control and status register of the FPGA top, on USER2.
// Interface : Capture-DR takes status_i, each shift moves one bit out to tdo_o and in from bit_i, Update-DR stores
//             the control bits if the last bit shifted in (REG_WE) is 1. run_o is the reset of the chip.
// Latency   : tdo_o changes one clock after rise_i.
// ----------------------------------------------------------------------------
module jtag_regs (
   input  logic                         clk,
   input  logic                         rst_n,
   input  logic                         sel_i,
   input  logic                         capture_i,
   input  logic                         update_i,
   input  logic                         shift_i,
   input  logic                         rise_i,
   input  logic                         bit_i,
   input  logic [acorn_pkg::REG_W-1:0]  status_i,
   output logic                         tdo_o,
   output logic [acorn_pkg::CTRL_W-1:0] ctrl_o,
   output logic                         run_o
);

   localparam int unsigned REG_W = acorn_pkg::REG_W;

   logic [REG_W-1:0]             shift_reg_q, shift_reg_next;
   logic [acorn_pkg::CTRL_W-1:0] ctrl_q, ctrl_next;
   logic                         run_q, run_next;

   always_comb begin : p_next
      shift_reg_next = shift_reg_q;
      ctrl_next      = ctrl_q;
      run_next       = !ctrl_q[acorn_pkg::C_HOLD];
      if (sel_i && capture_i) begin
         shift_reg_next = status_i;
      end else if (sel_i && shift_i && rise_i) begin
         shift_reg_next = {bit_i, shift_reg_q[REG_W-1:1]};
      end
      if (sel_i && update_i && shift_reg_q[acorn_pkg::REG_WE]) begin
         ctrl_next = shift_reg_q[acorn_pkg::CTRL_W-1:0];
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         shift_reg_q <= '0;
         ctrl_q      <= '0;
         run_q       <= 1'b0;
      end else begin
         shift_reg_q <= shift_reg_next;
         ctrl_q      <= ctrl_next;
         run_q       <= run_next;
      end
   end

   assign tdo_o  = shift_reg_q[0];
   assign ctrl_o = ctrl_q;
   assign run_o  = run_q;

endmodule
