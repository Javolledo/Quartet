// ----------------------------------------------------------------------------
// Module    : seq_timed
// Purpose   : the pending action of each thread, until the clock of its deadline (spec, section 4).
// Interface : set_i and drop_i come from the thread that executes, thread_i. due_i[k] says that this clock is the
//             deadline of the thread that executed k clocks ago. lost_o: set_i or drop_i removes an action that will
//             not be performed.
// Latency   : an action can be performed from the clock after set_i.
// ----------------------------------------------------------------------------
module seq_timed (
   input  logic            clk,
   input  logic            rst_n,
   input  logic [3:0]      run_i,
   input  logic [1:0]      thread_i,
   input  logic            set_i,
   input  logic            drop_i,
   input  logic [3:0]      pin_i,
   input  logic            level_i,
   input  logic            enable_i,
   input  logic [3:0]      due_i,
   output logic [3:0]      fire_o,
   output logic [3:0][3:0] pin_o,
   output logic [3:0]      level_o,
   output logic [3:0]      enable_o,
   output logic            lost_o
);

   logic [3:0]      turn;                          // one bit: the thread that executes
   logic [3:0]      due, waiting;                  // waiting: the action stays after this clock, if nobody touches it
   logic [3:0]      valid_q, valid_next;
   logic [3:0][3:0] pin_q;
   logic [3:0]      level_q, enable_q;

   for (genvar t = 0; t < quartet_pkg::N_THREAD; t++) begin : g_thread
      assign turn[t]       = (thread_i == 2'(t));
      assign due[t]        = due_i[thread_i - 2'(t)];
      assign fire_o[t]     = valid_q[t] && run_i[t] && due[t];
      assign waiting[t]    = valid_q[t] && run_i[t] && !due[t];
      assign valid_next[t] = (turn[t] && (set_i || drop_i)) ? set_i : waiting[t];

      always_ff @(posedge clk or negedge rst_n) begin : p_reg
         if (!rst_n) begin
            valid_q[t]  <= 1'b0;
            pin_q[t]    <= '0;
            level_q[t]  <= 1'b0;
            enable_q[t] <= 1'b0;
         end else begin
            valid_q[t] <= valid_next[t];
            if (turn[t] && set_i) begin
               pin_q[t]    <= pin_i;
               level_q[t]  <= level_i;
               enable_q[t] <= enable_i;
            end
         end
      end
   end

   assign lost_o   = (set_i || drop_i) && ((waiting & turn) != '0);
   assign pin_o    = pin_q;
   assign level_o  = level_q;
   assign enable_o = enable_q;

endmodule
