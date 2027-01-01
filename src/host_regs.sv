// ----------------------------------------------------------------------------
// Module    : host_regs
// Purpose   : registers of the whole chip: ID, SIZE, SUM and HERR, and the strobe for the ones of the pins (spec,
//             section 7).
// Interface : we_i writes wdata_i in waddr_i. served_i: a write with the data wdata_i was performed somewhere in the
//             chip, and it enters in SUM. lost_i raises HERR, and wins over a write that clears it.
// Latency   : reads in the same clock.
// ----------------------------------------------------------------------------
module host_regs #(
   parameter int unsigned N_CLUSTER = 1,
   parameter int unsigned N_LUT     = 16
) (
   input  logic                 clk,
   input  logic                 rst_n,
   input  logic                 we_i,
   input  logic [11:0]          waddr_i,
   input  logic [15:0]          wdata_i,
   input  logic [11:0]          raddr_i,
   output logic [15:0]          rdata_o,
   input  logic                 served_i,
   input  logic                 lost_i,
   output logic                 pin_we_o,          // to the pin matrix, with the low bits of waddr_i
   input  logic [N_CLUSTER-1:0] irq_i,
   input  logic [N_CLUSTER-1:0] irq_err_en_i,      // IRQEN[8] of each cluster: HERR also raises the interrupt
   output logic                 irq_o
);

   localparam int unsigned WORD_W     = quartet_pkg::WORD_W;
   localparam int unsigned ADDR_W     = quartet_pkg::ADDR_W;
   localparam logic [3:0]        PIN_LIMIT  = 4'(quartet_pkg::N_OUT);
   localparam logic [WORD_W-1:0] SIZE_VALUE = {4'd0, 8'(N_LUT), 4'(N_CLUSTER)};

   logic [WORD_W-1:0] sum_q, sum_old, sum_new;
   logic              herr_q, herr_clear;
   logic              irq_q;
   logic              set_sum;

   assign pin_we_o   = we_i && (waddr_i[ADDR_W-1:4] == quartet_pkg::CHIP_PIN0[ADDR_W-1:4]) &&
                       (waddr_i[3:0] < PIN_LIMIT);
   assign set_sum    = we_i && (waddr_i == quartet_pkg::CHIP_SUM);
   assign herr_clear = we_i && (waddr_i == quartet_pkg::CHIP_HERR) && wdata_i[0];

   // One adder keeps SUM, sets it and adds to it. A write to SUM itself only sets it.
   assign sum_old = set_sum ? '0 : sum_q;
   assign sum_new = served_i ? wdata_i : '0;

   always_comb begin : p_read
      case (raddr_i)
         quartet_pkg::CHIP_ID:   rdata_o = quartet_pkg::ID_VALUE;
         quartet_pkg::CHIP_SIZE: rdata_o = SIZE_VALUE;
         quartet_pkg::CHIP_SUM:  rdata_o = sum_q;
         quartet_pkg::CHIP_HERR: rdata_o = WORD_W'(herr_q);
         default:                rdata_o = '0;
      endcase
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         sum_q  <= '0;
         herr_q <= 1'b0;
         irq_q  <= 1'b0;
      end else begin
         sum_q  <= sum_old + sum_new;
         herr_q <= lost_i || (herr_q && !herr_clear);
         irq_q  <= (|irq_i) || ((|irq_err_en_i) && herr_q);
      end
   end

   assign irq_o = irq_q;

endmodule
