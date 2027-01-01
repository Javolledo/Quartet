# Coding rules

These rules apply to everything under `src/`. The goal is code that a reader who has never seen the chip can follow
file by file, and that the open tools (Yosys, Verilator, Icarus) read the same way.

- **Language:** SystemVerilog, the synthesizable subset listed in section 2.
- **Checked by:** `V` = Verilator `-Wall`, `Y` = Yosys `check -assert`, `P` = a script, `verif/rules.py` or
  `verif/structure.py`, `F` = formal proof, `verif/recovery`, `R` = review.
- **Exceptions:** write `// waive <ID>: <reason>` on the line that breaks the rule. No reason, no exception.
- The code in `prototype/` is older than these rules and does not follow them. It is there to back up numbers, and none of
  it goes to silicon.

## 1. Structure

| ID | Rule | Check |
|---|---|---|
| S-01 | One module or package per file, and the file has its name. | V, P |
| S-02 | One job per module. If its purpose needs an "and", split it. | R |
| S-03 | The `tt_um_*` wrapper holds only pins, the reset synchroniser, the input synchronisers and one instance of the core. | R |
| S-04 | Every asynchronous input goes through two flip-flops before any logic. | P |
| S-05 | Every pin output and every output enable comes straight from a flip-flop. | P |
| S-06 | Control and data path are separate blocks inside a module. | R |
| S-07 | Every flip-flop is driven and used, and every branch can be reached. | V, P, R |
| S-08 | A module used by a single parent starts with the parent's name: `lu_fabric` lives in `lu`. | R |

## 2. Language

| ID | Rule | Check |
|---|---|---|
| L-01 | Allowed: `logic`, `always_ff`, `always_comb`, `assign`, `enum`, packed `struct`, `package`, `generate for`/`if`, pure functions. | R |
| L-02 | Not allowed in RTL: `initial`, delays, `casex`, `casez`, `always @*`, `x` or `z` values, wildcard imports. | V, P |
| L-03 | `<=` only in `always_ff`, `=` only in `always_comb`. | V |
| L-04 | Both sides of an assignment, comparison or port have the same width. Extend or cut explicitly. | V |
| L-05 | Vectors go from high to low: `[W-1:0]`. | V |
| L-06 | A loop has constant bounds. | R |
| L-07 | Names are declared before use. Nothing is implicit. | V |
| L-08 | No literal numbers in the logic, except 0 and 1. Use a parameter or a package constant. | P |
| L-09 | No arrays of `struct`, no enum values in `? :`. Icarus stops with an error and Yosys reads the first one wrongly without failing. For several of something, use one packed array per field. | V, Y |

## 3. Names

| ID | Object | Style | Example |
|---|---|---|---|
| N-01 | Files, modules, signals | `lower_snake_case`, in English, and it says what the thing is | `bit_end` |
| N-02 | Parameters and constants | `UPPER_CASE` | `DIV_W` |
| N-03 | Types, state values | suffix `_t`, `UPPER_CASE` values | `state_t`, `SHIFT` |
| N-04 | Ports | suffix `_i` or `_o`, except `clk`, `rst_n` and the pins fixed by Tiny Tapeout | `load_i` |
| N-05 | Instances | prefix `u_` | `u_fabric` |
| N-06 | Blocks | prefix `p_` for processes, `g_` for generate | `p_next`, `g_lut` |
| N-07 | Flip-flop output, its next value | suffix `_q`, suffix `_next` | `state_q`, `state_next` |
| N-08 | A chain of copies, each one clock later. A single copy is N-07. | suffix `_q1`, `_q2` | `pin_q2` |
| N-09 | Counters | prefix `cnt_` | `cnt_bit_q` |
| N-10 | Active low | suffix `_n`. Anything else is active high. | `cs_n_i` |
| N-11 | Signals of one pipeline stage | prefix of the stage: `f_`, `d_`, `x_`, `w_` | `x_opcode_q` |

- **N-12.** A signal keeps its name through the whole hierarchy. Only the suffix changes.
- **N-13.** One-letter names only for loop variables.

Lint covers N-06, and `verif/rules.py` the suffixes of N-04, N-05 and N-07. The rest of this section is review.

## 4. Clock, reset and state

| ID | Rule | Check |
|---|---|---|
| C-01 | One clock, `clk`, rising edge. An external clock is a data signal: sample it and look for its edges. | P |
| C-02 | No gated or divided clocks. Use an enable. | P |
| C-03 | One reset, `rst_n`. It asserts at once and releases in step with the clock, in a single synchroniser module. | P |
| C-04 | Every flip-flop has a reset value in its `always_ff`. A value in the declaration is forbidden: it does nothing in silicon. | V, P |
| C-05 | Reset only drives reset pins. It never enters the logic. | V, P |
| C-06 | No latches. The only exception is the configuration bit, a library cell kept in `src/tech/`. Its gate comes straight from a flip-flop, and its data straight from a register that keeps still while the gate closes. | V, Y, P |
| C-07 | A state machine has an `enum`, one block for the next state and one for the registers. `default` returns to the reset state. Its register carries `fsm_encoding = "none"`, so that synthesis keeps the codes that were proved. | R, P |
| C-08 | Every counter returns to a known value from any value it can hold. | F, R |
| C-09 | Configuration made only of zeros does nothing: no pin driven, no event raised, no thread running. | test |
| C-10 | No state is a trap. Whatever a block holds, also what it can never reach, the normal way to stop it makes it forget it. | F, P |

## 5. Combinational logic and instances

| ID | Rule | Check |
|---|---|---|
| D-01 | `always_comb` starts by giving every output a default value. | V |
| D-02 | Every `case` is complete and has a `default`. | V |
| D-03 | A signal is assigned in one block only. | Y |
| D-04 | No combinational loops, whatever the configuration bits say. | V, Y |
| D-05 | Ports and parameters are connected by name, with plain signals and no logic. | R |
| D-06 | Every port appears in the instance. An unused output is written as `.name_o()`. | V |
| D-07 | Library cells and memory macros are instantiated only in `src/tech/`, next to a model for simulation. | R |
| D-08 | A target of the internal bus answers in exactly one clock. There is no ready or wait signal, so nothing can stop a thread. | test |
| D-09 | A read never changes state. The only exception is `RXD`, which clears its flag (spec, section 8). | test |

## 6. Layout and comments

| ID | Rule | Check |
|---|---|---|
| F-01 | Three spaces per level, no tabs, 120 columns at most, one statement per line. | P |
| F-02 | `begin` and `end` always, also for a single statement. Only a case item that gives a value to one signal may stay on its line. | P |
| F-03 | Every module has the header of section 8: purpose, interface, latency. | P |
| F-04 | Comment every register that is not obvious from its name, and every decision that a reader could question. | R |
| F-05 | A comment gives the reason. It does not repeat the line in words. | R |

## 7. Verification

| ID | Rule |
|---|---|
| T-01 | Every property claimed in the documentation names the test or the proof behind it (`verification.md`). |
| T-02 | Every test has a negative control: a fault put there on purpose that makes it fail. |
| T-03 | A bug adds the test that would have caught it, in the same commit as the fix. |
| T-04 | The other end of a protocol test is an independent model, not a copy of our own logic. |
| T-05 | Lint is clean on every commit: `verif/lint.sh`, which runs Verilator with `-Wall`, Icarus, Yosys and `verif/rules.py`. |
| T-06 | The main tests also run on the gate-level netlist before submission. |

## 8. Example

```systemverilog
// ----------------------------------------------------------------------------
// Module    : lu_shift_ctrl
// Purpose   : counts clocks and bits for the transmit shifter of a line unit.
// Interface : load_i starts a word of len_i + 1 bits, div_i + 1 clocks each.
//             stall_i repeats the current bit, for example to stuff a bit.
// Latency   : busy_o rises one clock after load_i.
// ----------------------------------------------------------------------------
module lu_shift_ctrl #(
   parameter int unsigned DIV_W = 10          // width of the bit timer
) (
   input  logic             clk,
   input  logic             rst_n,
   input  logic             load_i,           // ignored while a word is being sent
   input  logic             stall_i,
   input  logic [DIV_W-1:0] div_i,            // clocks per bit, minus one
   input  logic [3:0]       len_i,            // bits per word, minus one
   output logic             bit_end_o,        // high in the last clock of each bit
   output logic             busy_o
);

   typedef enum logic [0:0] {IDLE, SHIFT} state_t;

   (* fsm_encoding = "none" *)
   state_t           state_q, state_next;
   logic [DIV_W-1:0] cnt_clk_q, cnt_clk_next; // clocks already spent in this bit
   logic [3:0]       cnt_bit_q, cnt_bit_next; // bits left after this one
   logic             bit_end;

   assign bit_end   = (state_q == SHIFT) && (cnt_clk_q == div_i);
   assign bit_end_o = bit_end;
   assign busy_o    = (state_q == SHIFT);

   // Next state. A stalled bit restarts its timer but does not consume the bit counter.
   always_comb begin : p_next
      state_next   = state_q;
      cnt_clk_next = cnt_clk_q;
      cnt_bit_next = cnt_bit_q;
      case (state_q)
         IDLE: begin
            if (load_i) begin
               state_next   = SHIFT;
               cnt_clk_next = '0;
               cnt_bit_next = len_i;
            end
         end
         SHIFT: begin
            if (!bit_end) begin
               cnt_clk_next = cnt_clk_q + DIV_W'(1);
            end else begin
               cnt_clk_next = '0;
               if (!stall_i) begin
                  if (cnt_bit_q == 4'd0) begin
                     state_next = IDLE;
                  end else begin
                     cnt_bit_next = cnt_bit_q - 4'd1;
                  end
               end
            end
         end
         default: state_next = IDLE;
      endcase
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         state_q   <= IDLE;
         cnt_clk_q <= '0;
         cnt_bit_q <= '0;
      end else begin
         state_q   <= state_next;
         cnt_clk_q <= cnt_clk_next;
         cnt_bit_q <= cnt_bit_next;
      end
   end

endmodule
```
