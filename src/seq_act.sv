// ----------------------------------------------------------------------------
// Module    : seq_act
// Purpose   : pin action of the instructions out, in, hi, lo and z (spec, section 4).
// Interface : now_i performs it in this clock, if the instruction has one. level_o and enable_o are those of pin p,
//             for an action that has to wait. In act_now_o the level and the enable of a pin only count if its mask is
//             1, and all is 0 when nothing is performed.
// Latency   : combinational.
// ----------------------------------------------------------------------------
module seq_act (
   input  logic [15:0]           instr_i,
   input  logic                  now_i,            // the instruction executes, and does not wait for a deadline
   input  logic                  timed_i,          // option t: only pin p moves
   input  logic [15:0]           osr_i,            // r6
   output logic                  level_o,
   output logic                  enable_o,
   output quartet_pkg::act_now_t act_now_o
);

   logic        op_out, op_in, op_pin;
   logic        high;                              // v of hi, lo and z. In out, m: the first bit is the highest
   logic        four, second;                      // option q, and option c or x: pin k also moves
   logic        moves;                             // some pin moves in this clock
   logic [3:0]  level_four;                        // levels of the four pins that share bits 3:2 of their number
   logic        level_k;
   logic [15:0] mask_p, mask_k, level;

   logic        unused_middle;
   assign unused_middle = ^osr_i[11:4];            // out takes bits only from the two ends of r6

   assign op_out = (instr_i[15:12] == quartet_pkg::OP_OUT);
   assign op_in  = (instr_i[15:12] == quartet_pkg::OP_IN);
   assign op_pin = (instr_i[15:12] == quartet_pkg::OP_PIN);
   assign high   = instr_i[7];
   assign four   = op_out && instr_i[4] && !timed_i;
   assign second = (op_pin ? instr_i[4] : instr_i[5]) && !timed_i;

   assign moves  = now_i && (op_out || op_pin || (op_in && second));

   assign level_o    = op_pin ? high : (high ? osr_i[15] : osr_i[0]);
   assign enable_o   = !op_pin || instr_i[6];
   assign level_four = four ? (high ? osr_i[15:12] : osr_i[3:0]) : {4{level_o}};
   assign level_k    = op_in || (op_pin && !high);

   for (genvar i = 0; i < 16; i++) begin : g_pin
      assign mask_p[i] = moves && !op_in && (instr_i[11:10] == 2'(i / 4)) && (four || (instr_i[9:8] == 2'(i % 4)));
      assign mask_k[i] = moves && second && (instr_i[3:0] == 4'(i));
      assign level[i]  = mask_k[i] ? level_k : (moves && level_four[i % 4]);
   end

   assign act_now_o.mask   = mask_p | mask_k;
   assign act_now_o.level  = level;
   assign act_now_o.enable = {16{moves && enable_o}};

endmodule
