// ----------------------------------------------------------------------------
// Module    : seq_alu
// Purpose   : result of every instruction that writes a register, a flag, the deadline or an address (spec, section 4).
// Interface : a_i is register d. b_i is register s, except where seq chooses another one: r6 in out, r7 in in, and d
//             in waitt, sync and at. pin_bit_i and pin_four_i are the levels for in, met_i is the condition of waitp.
//             In the other instructions result_o has no meaning.
// Latency   : combinational.
// ----------------------------------------------------------------------------
module seq_alu (
   input  logic [15:0] instr_i,
   input  logic [1:0]  thread_i,
   input  logic [15:0] a_i,
   input  logic [15:0] b_i,
   input  logic [quartet_pkg::MEM_W-1:0] pc_i,
   input  logic [15:0] time_i,
   input  logic [15:0] high_late_i,
   input  logic [15:0] lag_i,             // TIME - deadline
   input  logic        pin_bit_i,
   input  logic [3:0]  pin_four_i,
   input  logic        met_i,
   input  logic [7:0]  flag_seen_i,
   output logic [15:0] result_o,
   output logic        lower_o            // in cmp and cmpi: a is lower than the other number, without sign
);

   // One adder and one result for all. Each operand, and the result, is the OR of the sources whose bit is 1 here.
   typedef enum logic [7:0] {
      X_ZERO    = 8'b0000_0000,
      X_A_LOW   = 8'b0000_0001,
      X_A       = 8'b0000_0011,
      X_TIME    = 8'b0000_0100,
      X_HIGH    = 8'b0000_1000,                    // high half of TIME
      X_LAG     = 8'b0001_0000,
      X_PC      = 8'b0010_0000,
      X_OFFSET  = 8'b0100_0000,                    // imm6
      X_PAGE    = 8'b1000_0000,                    // t x 0x100
      X_ADDRESS = 8'b1100_0000                     // a whole address, without register
   } x_t;

   typedef enum logic [3:0] {
      Y_ZERO     = 4'b0000,
      Y_B_LOW    = 4'b0001,
      Y_B        = 4'b0011,
      Y_IMM      = 4'b0100,
      Y_IMM_HIGH = 4'b1000
   } y_t;

   typedef enum logic [10:0] {
      R_SUM    = 11'b000_0000_0001,
      R_AND    = 11'b000_0000_0010,
      R_XOR    = 11'b000_0000_0100,
      R_OR     = 11'b000_0000_0110,
      R_UP1    = 11'b000_0000_1000,                 // shifts to the left and to the right, one bit or four
      R_UP4    = 11'b000_0001_0000,
      R_DOWN1  = 11'b000_0010_0000,
      R_DOWN4  = 11'b000_0100_0000,
      R_SWAP   = 11'b000_1000_0000,
      R_PARITY = 11'b001_0000_0000,
      R_MET    = 11'b010_0000_0000,                // waitp and waite: not 0 if the condition was met
      R_SEEN   = 11'b100_0000_0000
   } r_t;

   localparam logic [1:0] SHORT_SYS  = 2'b10;      // bits 5:4 of a short address. 00 and 01 are the line units
   localparam logic [1:0] SHORT_PAIR = 2'b11;

   logic [3:0]  op, fn;
   logic [1:0]  time_op, short_page;
   logic [7:0]  imm;
   logic        imm_sign;                          // only addi has a number with sign
   logic        half;                              // the second instruction of ldi, addi and cmpi
   logic        first_high, four;                  // options m and q of out and in
   logic        base_page, base_short;             // ld and st with 6 or 7 as s

   x_t          x_sel;
   y_t          y_sel;
   r_t          r_sel;
   logic        invert, carry;                     // sum = x + (y or its inverse) + carry
   logic [3:0]  page, page_own, page_pair, page_line;
   logic [5:0]  offset;
   logic [15:0] x, y, sum, sum_cut;
   logic        carry_out;
   logic [3:0]  fill_four;                         // bits that enter in the shifts
   logic        fill_one;

   logic        unused_d;
   assign unused_d   = ^instr_i[11:9];             // the number of register d is used only in seq

   assign op         = instr_i[15:12];
   assign fn         = instr_i[3:0];
   assign time_op    = instr_i[8:7];
   assign short_page = instr_i[5:4];
   assign imm        = instr_i[7:0];
   assign half       = instr_i[8];
   assign imm_sign   = (op == quartet_pkg::OP_ADDI) && !half && imm[7];
   assign first_high = instr_i[7];
   assign base_page  = (op != quartet_pkg::OP_ALU) && (instr_i[8:6] == quartet_pkg::REG_OSR);
   assign base_short = (op != quartet_pkg::OP_ALU) && (instr_i[8:6] == quartet_pkg::REG_ISR);

   // A timed out moves one pin, whatever q says
   assign four       = instr_i[4] && !((op == quartet_pkg::OP_OUT) && instr_i[6]);

   // ---- Control ----
   always_comb begin : p_control
      x_sel  = X_A;
      y_sel  = Y_B;
      r_sel  = R_SUM;
      invert = 1'b0;
      carry  = 1'b0;
      case (op)
         quartet_pkg::OP_LDI: begin
            if (half) begin
               x_sel = X_A_LOW;
               y_sel = Y_IMM_HIGH;
            end else begin
               x_sel = X_ZERO;
               y_sel = Y_IMM;
            end
         end
         quartet_pkg::OP_ADDI, quartet_pkg::OP_CMPI: begin
            y_sel = Y_IMM;
            if (half) begin
               r_sel = R_AND;
            end else begin
               invert = (op == quartet_pkg::OP_CMPI);
               carry  = (op == quartet_pkg::OP_CMPI);
            end
         end
         quartet_pkg::OP_ALU: begin
            case (fn)
               quartet_pkg::FN_SUB, quartet_pkg::FN_CMP: begin
                  invert = 1'b1;
                  carry  = 1'b1;
               end
               quartet_pkg::FN_AND:  r_sel = R_AND;
               quartet_pkg::FN_OR:   r_sel = R_OR;
               quartet_pkg::FN_XOR:  r_sel = R_XOR;
               quartet_pkg::FN_SHL:  r_sel = R_UP1;
               quartet_pkg::FN_SHR:  r_sel = R_DOWN1;
               quartet_pkg::FN_ROR4: r_sel = R_DOWN4;
               quartet_pkg::FN_SWAP: r_sel = R_SWAP;
               quartet_pkg::FN_PAR:  r_sel = R_PARITY;
               quartet_pkg::FN_MOV:  x_sel = X_ZERO;
               quartet_pkg::FN_NOT: begin
                  x_sel  = X_ZERO;
                  invert = 1'b1;
               end
               quartet_pkg::FN_NOW: begin
                  x_sel = X_TIME;
                  y_sel = Y_ZERO;
               end
               quartet_pkg::FN_NOWH: begin
                  x_sel = X_HIGH;
                  y_sel = Y_ZERO;
               end
               quartet_pkg::FN_OWN: begin
                  x_sel = X_PAGE;
                  y_sel = Y_B_LOW;
               end
               default: r_sel = R_SUM;
            endcase
         end
         quartet_pkg::OP_DJNZ: begin
            y_sel  = Y_ZERO;
            invert = 1'b1;
         end
         quartet_pkg::OP_OUT, quartet_pkg::OP_IN: begin
            case ({first_high, four})
               2'b00:   r_sel = R_DOWN1;
               2'b01:   r_sel = R_DOWN4;
               2'b10:   r_sel = R_UP1;             // waive L-08: {first_high, four}
               default: r_sel = R_UP4;
            endcase
         end
         quartet_pkg::OP_WAITP: r_sel = R_MET;
         quartet_pkg::OP_WAITE: r_sel = R_SEEN;
         quartet_pkg::OP_TIME: begin               // the new lag is the one of now, 0 or TIME, minus d
            invert = 1'b1;
            carry  = 1'b1;
            case (time_op)
               quartet_pkg::TIME_WAITT: x_sel = X_LAG;
               quartet_pkg::TIME_SYNC:  x_sel = X_ZERO;
               default:                 x_sel = X_TIME;
            endcase
         end
         quartet_pkg::OP_LD, quartet_pkg::OP_ST: begin
            x_sel = X_OFFSET;
            if (base_page || base_short) begin
               x_sel = X_ADDRESS;
               y_sel = Y_ZERO;
            end
         end
         quartet_pkg::OP_JAL: begin
            x_sel = X_PC;
            y_sel = Y_ZERO;
            carry = 1'b1;
         end
         default: r_sel = R_SUM;
      endcase
   end

   // ---- Operands ----
   assign page_own  = {2'b00, thread_i};
   assign page_pair = {2'b00, thread_i ^ 2'b01};
   assign page_line = quartet_pkg::PAGE_LU0 | {3'b000, instr_i[4] ^ thread_i[1]};
   assign offset    = {short_page & {2{!base_short}}, fn};

   always_comb begin : p_page
      page = page_own;
      if (base_short) begin
         case (short_page)
            SHORT_SYS:  page = quartet_pkg::PAGE_SYS;
            SHORT_PAIR: page = page_pair;
            default:    page = page_line;
         endcase
      end
   end

   assign x = ({{8{x_sel[1]}}, {8{x_sel[0]}}} & a_i)
            | ({16{x_sel[2]}} & time_i)
            | ({16{x_sel[3]}} & high_late_i)
            | ({16{x_sel[4]}} & lag_i)
            | ({16{x_sel[5]}} & {6'd0, pc_i})
            | ({16{x_sel[6]}} & {10'd0, offset})
            | ({16{x_sel[7]}} & {4'd0, page, 8'd0});

   assign y = (({{8{y_sel[1]}}, {8{y_sel[0]}}} & b_i)
            | ({16{y_sel[2]}} & {{8{imm_sign}}, imm})
            | ({16{y_sel[3]}} & {imm, 8'd0})) ^ {16{invert}};

   // ---- Result ----
   assign {carry_out, sum} = {1'b0, x} + {1'b0, y} + 17'(carry);
   assign lower_o          = !carry_out;

   assign fill_four = (op == quartet_pkg::OP_IN) ? pin_four_i : ({4{op == quartet_pkg::OP_ALU}} & b_i[3:0]);
   assign fill_one  = (op == quartet_pkg::OP_IN) && pin_bit_i;

   // The address that jal leaves has 10 bits: after 0x3FF comes 0.
   assign sum_cut = {sum[15:11], sum[10] && !x_sel[5], sum[9:0]};

   assign result_o = ({16{r_sel[0]}} & sum_cut)
                   | ({16{r_sel[1]}} & x & y)
                   | ({16{r_sel[2]}} & (x ^ y))
                   | ({16{r_sel[3]}} & {b_i[14:0], fill_one})
                   | ({16{r_sel[4]}} & {b_i[11:0], fill_four})
                   | ({16{r_sel[5]}} & {fill_one, b_i[15:1]})
                   | ({16{r_sel[6]}} & {fill_four, b_i[15:4]})
                   | ({16{r_sel[7]}} & {b_i[7:0], b_i[15:8]})
                   | {15'd0, r_sel[8] && (^b_i)}
                   | {15'd0, r_sel[9] && met_i}
                   | ({16{r_sel[10]}} & {8'd0, flag_seen_i});

endmodule
