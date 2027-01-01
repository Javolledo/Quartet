// ----------------------------------------------------------------------------
// Module    : seq
// Purpose   : executes the instructions of the four threads of a cluster, one per clock (spec, sections 2 to 5).
// Interface : thread TIME mod 4 executes, thread (TIME + 2) mod 4 fetches. Everything with the word "now" belongs to
//             the thread that executes. bus_rdata_i answers bus_req_o one clock later. time_i has to be TIME since
//             reset, because the deadlines are kept as a distance to it.
// Latency   : an instruction executes two clocks after its fetch. A pin action leaves in the clock of the instruction.
// ----------------------------------------------------------------------------
module seq (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [15:0]               time_i,       // TIME[15:0]
   input  logic [15:0]               high_late_i,  // high half of TIME four clocks ago
   input  logic [3:0]                run_i,
   output logic [quartet_pkg::MEM_W-1:0] fetch_addr_o,
   input  logic [15:0]               fetch_data_i, // word of the address of the clock before
   input  logic [quartet_pkg::N_IN-1:0] pin_i,     // after the synchroniser
   input  logic [1:0]                line3_i,      // line 3 of line units 1 and 0, one clock late
   output quartet_pkg::act_now_t     act_now_o,    // action of the thread that executes
   output logic [3:0]                act_timed_fire_o,     // the pending action of thread t happens in this clock
   output logic [3:0][3:0]           act_timed_pin_o,
   output logic [3:0]                act_timed_level_o,
   output logic [3:0]                act_timed_enable_o,
   output quartet_pkg::bus_req_t     bus_req_o,
   input  logic [15:0]               bus_rdata_i,
   output logic                      flag_look_o,  // waite or teste executes
   output logic                      flag_line_o,  // bit h: looks at the flags of the line units
   output logic [7:0]                flag_mask_o,
   input  logic [7:0]                flag_seen_i,  // flags raised now, inside the mask
   output logic                      flag_take_o,  // it finishes: clear flag_seen_i
   output quartet_pkg::sig_kind_t    sig_kind_o,
   output logic [7:0]                sig_mask_o,
   output logic [3:0][quartet_pkg::MEM_W-1:0] pc_o,         // for PC0 to PC3
   output logic [3:0]                err_late_o,   // one bit per thread, in the clock of the error
   output logic [3:0]                err_lost_o,
   output logic [3:0]                err_illegal_o
);

   // What a thread keeps from one instruction to the next walks with it, as in seq_regs: place 0 is the thread that
   // executes, place k the one that executed k clocks ago. Only pc and the pending actions stay in a fixed place,
   // because other modules see them by the number of the thread. Instead of the deadline there is its lag, TIME -
   // deadline, the number D of the specification. It grows 4 from one instruction to the next, all of it when passing
   // from place 1 to place 2.
   localparam logic [15:0] LAG_STEP   = 16'd4;
   localparam logic [15:0] LAG1_RESET = 16'hFFFF;    // after reset, with all the deadlines at 0
   localparam logic [15:0] LAG2_RESET = 16'd2;
   localparam logic [15:0] LAG3_RESET = 16'd1;
   localparam logic [15:0] LAST_LOOP  = 16'd1;       // djnz leaves 0 and does not jump

   logic [1:0]       thread, f_thread, d_thread;    // the one that executes, that fetches, and the one in between
   logic             d_run_q, x_run_q;              // RUN was 1 since the fetch, up to the clock before
   logic [15:0]      x_instr_q;
   logic             exec;                          // the instruction in x_instr_q executes in this clock
   logic             done;                          // and does not have to wait

   logic [3:0]       op, fn, ctrl;
   logic [2:0]       d, s;                          // fields of the registers
   logic [2:0]       condition;                     // of a jump
   logic [1:0]       time_op;
   logic             half;                          // the second instruction of ldi, addi and cmpi
   logic             op_ctrl, op_out, op_pin, op_time, op_wait_flag;
   logic             compare, illegal;

   logic [3:0][quartet_pkg::MEM_W-1:0] pc_q, pc;    // pc: with the effect of RUN in this clock
   logic [quartet_pkg::MEM_W-1:0]      x_pc, pc_step, pc_next;
   logic             jump, jump_reg;

   logic [2:0]       b_sel;
   logic [15:0]      a, b, result;
   logic             lower;
   logic             reg_we, flag_we;
   logic [2:0]       reg_sel;
   logic             w_we_q, w_load_q;              // write of the clock after the instruction
   logic [2:0]       w_sel_q;
   logic [15:0]      w_result_q, w_data;

   logic [3:0]       z_q, n_q, stale_q;             // bit k: place k
   logic             z, n, z_next, n_next, stale, stale_next;
   logic [15:0]      lag0_q, lag1_q, lag2_q, lag3_q;
   logic [15:0]      lag_next;
   logic             soon0_q, soon1, soon2_q, soon3_q;  // that deadline is near: see below
   logic [3:0]       due_now;                       // place k: this clock is exactly the deadline
   logic             due;                           // the deadline is now, in the past or stale
   logic             new_deadline;                  // sync or at

   logic [15:0]      pin_all;
   logic [3:0]       pin_four;
   logic             pin_bit, met, found;
   logic             store_found;                   // option g of waite
   logic             give_up_pin, give_up_flag;     // they finish without the condition

   logic             timed, act_now, act_set, act_level, act_enable;
   logic             late, lost;

   assign thread   = time_i[1:0];
   assign f_thread = {!thread[1], thread[0]};
   assign d_thread = thread + 2'd1;

   // ---- Fetch: clock c - 2 sends the address, the word arrives in clock c - 1 and executes in clock c ----
   assign fetch_addr_o = pc[f_thread];
   assign exec         = x_run_q && run_i[thread];

   always_ff @(posedge clk or negedge rst_n) begin : p_fetch
      if (!rst_n) begin
         d_run_q   <= 1'b0;
         x_run_q   <= 1'b0;
         x_instr_q <= '0;
      end else begin
         d_run_q   <= run_i[f_thread];
         x_run_q   <= d_run_q && run_i[d_thread];
         x_instr_q <= fetch_data_i;
      end
   end

   // ---- Decoding ----
   assign op           = x_instr_q[15:12];
   assign fn           = x_instr_q[3:0];
   assign ctrl         = x_instr_q[11:8];
   assign d            = x_instr_q[11:9];
   assign s            = x_instr_q[8:6];
   assign condition    = x_instr_q[11:9];
   assign time_op      = x_instr_q[8:7];
   assign half         = x_instr_q[8];
   assign op_ctrl      = (op == quartet_pkg::OP_CTRL);
   assign op_out       = (op == quartet_pkg::OP_OUT);
   assign op_pin       = (op == quartet_pkg::OP_PIN);
   assign op_time      = (op == quartet_pkg::OP_TIME);
   assign op_wait_flag = (op == quartet_pkg::OP_WAITE);
   assign compare      = ((op == quartet_pkg::OP_CMPI) && !half)
                      || ((op == quartet_pkg::OP_ALU) && (fn == quartet_pkg::FN_CMP));
   assign new_deadline = op_time && ((time_op == quartet_pkg::TIME_SYNC) || (time_op == quartet_pkg::TIME_AT));
   assign illegal      = (op_ctrl && (ctrl > quartet_pkg::CTRL_SIGNALX))
                      || (op_time && !new_deadline && (time_op != quartet_pkg::TIME_WAITT));

   // Registers that the instruction reads and writes, and whether it changes the flags
   always_comb begin : p_decode
      b_sel   = s;
      reg_sel = d;
      reg_we  = 1'b0;
      flag_we = 1'b0;
      case (op)
         quartet_pkg::OP_LDI, quartet_pkg::OP_DJNZ, quartet_pkg::OP_LD, quartet_pkg::OP_JAL: begin
            reg_we = 1'b1;
         end
         quartet_pkg::OP_ADDI: begin
            reg_we  = 1'b1;
            flag_we = 1'b1;
         end
         quartet_pkg::OP_ALU: begin
            reg_we  = (fn != quartet_pkg::FN_CMP);
            flag_we = (fn <= quartet_pkg::FN_SHR) || (fn == quartet_pkg::FN_PAR) || (fn == quartet_pkg::FN_CMP);
         end
         quartet_pkg::OP_OUT: begin
            b_sel   = quartet_pkg::REG_OSR;
            reg_sel = quartet_pkg::REG_OSR;
            reg_we  = 1'b1;
         end
         quartet_pkg::OP_IN: begin
            b_sel   = quartet_pkg::REG_ISR;
            reg_sel = quartet_pkg::REG_ISR;
            reg_we  = 1'b1;
         end
         quartet_pkg::OP_TIME: begin
            b_sel = d;
         end
         quartet_pkg::OP_WAITP, quartet_pkg::OP_CMPI: begin
            flag_we = 1'b1;
         end
         quartet_pkg::OP_WAITE: begin
            reg_sel = quartet_pkg::REG_ISR;
            reg_we  = store_found;
            flag_we = 1'b1;
         end
         default: begin
            reg_we = 1'b0;
         end
      endcase
   end

   // ---- Pins and flags that the instruction looks at ----
   assign pin_all  = {1'b0, line3_i[!thread[1]], line3_i[thread[1]], pin_i};
   assign pin_four = pin_all[{x_instr_q[11:10], 2'b00} +: 4];
   assign pin_bit  = pin_four[x_instr_q[9:8]];
   assign met      = (pin_bit == x_instr_q[7]);
   assign found    = (flag_seen_i != '0);

   // ---- Waiting ----
   assign store_found  = x_instr_q[11];
   assign give_up_pin  = x_instr_q[5] || (x_instr_q[6] && due);
   assign give_up_flag = x_instr_q[10] || (x_instr_q[8] && due);

   always_comb begin : p_done
      done = exec;
      case (op)
         quartet_pkg::OP_WAITP: done = exec && (met || give_up_pin);
         quartet_pkg::OP_WAITE: done = exec && (found || give_up_flag);
         quartet_pkg::OP_TIME:  done = exec && (due || (time_op != quartet_pkg::TIME_WAITT));
         default:               done = exec;
      endcase
   end

   // ---- Program counters ----
   always_comb begin : p_jump
      case (op)
         quartet_pkg::OP_JAL:  jump = 1'b1;
         quartet_pkg::OP_DJNZ: jump = (a != LAST_LOOP);
         quartet_pkg::OP_JUMP: begin
            case (condition)
               quartet_pkg::JUMP_Z:       jump = z;
               quartet_pkg::JUMP_NOT_Z:   jump = !z;
               quartet_pkg::JUMP_N:       jump = n;
               quartet_pkg::JUMP_NOT_N:   jump = !n;
               quartet_pkg::JUMP_DUE:     jump = due;
               quartet_pkg::JUMP_NOT_DUE: jump = !due;
               default:                   jump = 1'b1;
            endcase
         end
         default: jump = 1'b0;
      endcase
   end

   assign jump_reg = (op == quartet_pkg::OP_JUMP) && (condition == quartet_pkg::JUMP_REG);
   assign x_pc     = pc_q[thread];
   assign pc_step  = jump ? {x_instr_q[8], x_instr_q[8:0]} : 10'd1;
   assign pc_next  = jump_reg ? b[quartet_pkg::MEM_W-1:0] : (x_pc + pc_step);

   for (genvar t = 0; t < quartet_pkg::N_THREAD; t++) begin : g_pc
      localparam logic [quartet_pkg::MEM_W-1:0] PC_START = {2'(t), 8'd0};

      assign pc[t] = run_i[t] ? pc_q[t] : PC_START;

      always_ff @(posedge clk or negedge rst_n) begin : p_reg
         if (!rst_n) begin
            pc_q[t] <= PC_START;
         end else if (done && (thread == 2'(t))) begin
            pc_q[t] <= pc_next;
         end else begin
            pc_q[t] <= pc[t];
         end
      end
   end

   assign pc_o = pc;

   // ---- Registers and flags ----
   seq_alu u_alu (
      .instr_i(x_instr_q),
      .thread_i(thread),
      .a_i(a),
      .b_i(b),
      .pc_i(x_pc),
      .time_i(time_i),
      .high_late_i(high_late_i),
      .lag_i(lag0_q),
      .pin_bit_i(pin_bit),
      .pin_four_i(pin_four),
      .met_i(met),
      .flag_seen_i(flag_seen_i),
      .result_o(result),
      .lower_o(lower)
   );

   assign w_data = w_load_q ? bus_rdata_i : w_result_q;

   seq_regs u_regs (
      .clk(clk),
      .rst_n(rst_n),
      .a_sel_i(d),
      .b_sel_i(b_sel),
      .a_o(a),
      .b_o(b),
      .w_we_i(w_we_q),
      .w_sel_i(w_sel_q),
      .w_data_i(w_data)
   );

   always_ff @(posedge clk or negedge rst_n) begin : p_write
      if (!rst_n) begin
         w_we_q     <= 1'b0;
         w_load_q   <= 1'b0;
         w_sel_q    <= '0;
         w_result_q <= '0;
      end else begin
         w_we_q     <= done && reg_we;
         w_load_q   <= (op == quartet_pkg::OP_LD);
         w_sel_q    <= reg_sel;
         w_result_q <= result;
      end
   end

   // The result of waitp and waite is 0 if the condition was not met, so their flags need nothing special.
   assign z      = z_q[0];
   assign n      = n_q[0];
   assign z_next = (done && flag_we) ? (result == '0) : z;
   assign n_next = (done && flag_we) ? (compare ? lower : result[15]) : n;

   // ---- Deadlines ----
   assign stale      = stale_q[0];
   assign due        = !lag0_q[15] || stale;
   assign lag_next   = (done && op_time && !illegal) ? result : lag0_q;
   assign stale_next = !(done && new_deadline) && (stale || (!lag0_q[15] && (lag0_q >= quartet_pkg::STALE_AGE)));

   // A lag from -4 to -1 in place 1 means that the deadline is 1 to 4 clocks after the last turn of the thread. The
   // two low bits, which do not change on the way, say in which of them.
   assign soon1      = (lag1_q[15:2] == '1);
   assign due_now[0] = soon0_q && (lag0_q[1:0] == 2'd0);
   assign due_now[1] = soon1   && (lag1_q[1:0] == 2'd3);      // waive L-08: the low bits of -1
   assign due_now[2] = soon2_q && (lag2_q[1:0] == 2'd2);      // waive L-08: the low bits of -2
   assign due_now[3] = soon3_q && (lag3_q[1:0] == 2'd1);

   always_ff @(posedge clk or negedge rst_n) begin : p_places
      if (!rst_n) begin
         z_q     <= '0;
         n_q     <= '0;
         stale_q <= '0;
         soon2_q <= 1'b0;
         soon3_q <= 1'b0;
         soon0_q <= 1'b0;
         lag0_q  <= '0;
         lag1_q  <= LAG1_RESET;
         lag2_q  <= LAG2_RESET;
         lag3_q  <= LAG3_RESET;
      end else begin
         z_q     <= {z_q[2:1], z_next, z_q[3]};
         n_q     <= {n_q[2:1], n_next, n_q[3]};
         stale_q <= {stale_q[2:1], stale_next, stale_q[3]};
         soon2_q <= soon1;
         soon3_q <= soon2_q;
         soon0_q <= soon3_q;
         lag1_q  <= lag_next;
         lag2_q  <= lag1_q + LAG_STEP;
         lag3_q  <= lag2_q;
         lag0_q  <= lag3_q;
      end
   end

   // ---- Pin actions ----
   assign timed   = (op_out && x_instr_q[6]) || (op_pin && x_instr_q[5]);
   assign act_now = exec && (!timed || due);
   assign act_set = exec && timed && !due;
   assign late    = exec && timed && due && (stale || !due_now[0]);

   seq_act u_act (
      .instr_i(x_instr_q),
      .now_i(act_now),
      .timed_i(timed),
      .osr_i(b),
      .level_o(act_level),
      .enable_o(act_enable),
      .act_now_o(act_now_o)
   );

   seq_timed u_timed (
      .clk(clk),
      .rst_n(rst_n),
      .run_i(run_i),
      .thread_i(thread),
      .set_i(act_set),
      .drop_i(done && new_deadline),
      .pin_i(x_instr_q[11:8]),
      .level_i(act_level),
      .enable_i(act_enable),
      .due_i(due_now),
      .fire_o(act_timed_fire_o),
      .pin_o(act_timed_pin_o),
      .level_o(act_timed_level_o),
      .enable_o(act_timed_enable_o),
      .lost_o(lost)
   );

   // ---- Bus, mailboxes and errors ----
   assign bus_req_o.valid = exec && ((op == quartet_pkg::OP_LD) || (op == quartet_pkg::OP_ST));
   assign bus_req_o.write = (op == quartet_pkg::OP_ST);
   assign bus_req_o.addr  = result[quartet_pkg::ADDR_W-1:0];
   assign bus_req_o.data  = a;

   assign flag_look_o = exec && op_wait_flag;
   assign flag_line_o = x_instr_q[9];
   assign flag_mask_o = x_instr_q[7:0];
   assign flag_take_o = done && op_wait_flag;
   assign sig_mask_o  = x_instr_q[7:0];

   always_comb begin : p_signal
      sig_kind_o = quartet_pkg::SIG_NONE;
      if (exec && op_ctrl) begin
         case (ctrl)
            quartet_pkg::CTRL_SIGNAL:  sig_kind_o = quartet_pkg::SIG_CLUSTER;
            quartet_pkg::CTRL_NOTIFY:  sig_kind_o = quartet_pkg::SIG_HOST;
            quartet_pkg::CTRL_SIGNALX: sig_kind_o = quartet_pkg::SIG_OTHER;
            default:                   sig_kind_o = quartet_pkg::SIG_NONE;
         endcase
      end
   end

   for (genvar t = 0; t < quartet_pkg::N_THREAD; t++) begin : g_error
      assign err_late_o[t]    = late && (thread == 2'(t));
      assign err_lost_o[t]    = lost && (thread == 2'(t));
      assign err_illegal_o[t] = exec && illegal && (thread == 2'(t));
   end

endmodule
