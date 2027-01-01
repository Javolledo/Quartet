// ----------------------------------------------------------------------------
// Module    : host_spi
// Purpose   : serial side of the host port: counts the bits of the SPI, mode 0, and says when a word begins and ends
//             (spec, section 12).
// Interface : the first word after the select is a command, with its bit 15 at 1 for a write. Every event lasts one
//             clock, the one in which the rising edge of sck_i is seen. word_o is complete in cmd_o and written_o, and
//             all but its bit 0 keep still in the two clocks after written_o. rdata_i is taken in take_o.
// Latency   : miso_o changes one clock after the rising edge of sck_i.
// ----------------------------------------------------------------------------
module host_spi (
   input  logic        clk,
   input  logic        rst_n,
   input  logic        cs_n_i,                     // the three inputs come from the synchronisers
   input  logic        sck_i,
   input  logic        mosi_i,
   output logic        miso_o,
   output logic [15:0] word_o,
   output logic        cmd_o,                      // the command is complete
   output logic        written_o,                  // a word to write is complete
   output logic        want_o,                     // first bit of a word of a read: time to ask for the next one
   output logic        take_o,                     // last bit: the next one has to be in rdata_i
   input  logic [15:0] rdata_i
);

   localparam int unsigned WORD_W   = quartet_pkg::WORD_W;
   localparam int unsigned SHIFT_W  = WORD_W - 1;  // the other bit is mosi_i when it receives, and miso_q when it sends
   localparam logic [3:0]  LAST_BIT = 4'd15;

   typedef enum logic [1:0] {COMMAND, WRITE, READ} state_t;

   (* fsm_encoding = "none" *)                     // synthesis keeps the codes: no value is without a way out
   state_t             state_q, state_next;
   logic [3:0]         cnt_bit_q, cnt_bit_next;    // bits of this word that have arrived
   logic               sck_q;
   logic               rise, first, last, write;
   logic [SHIFT_W-1:0] shift_q, shift_next;        // one register for both directions: a transfer only uses one
   logic [SHIFT_W-1:0] shifted;
   logic               shift_msb;
   logic               miso_q, miso_next;

   assign rise      = !cs_n_i && sck_i && !sck_q;
   assign first     = rise && (cnt_bit_q == '0);
   assign last      = rise && (cnt_bit_q == LAST_BIT);
   assign word_o    = {shift_q, mosi_i};
   assign write     = word_o[WORD_W-1];            // in a command
   assign shifted   = {shift_q[SHIFT_W-2:0], mosi_i};
   assign shift_msb = shift_q[SHIFT_W-1];
   assign cmd_o     = last && (state_q == COMMAND);
   assign written_o = last && (state_q == WRITE);
   assign want_o    = first && (state_q == READ);
   assign take_o    = last && (state_q == READ);

   // Control path. Raising the select takes it to the start from any state.
   always_comb begin : p_ctrl_next
      cnt_bit_next = cnt_bit_q + {3'd0, rise};
      state_next   = state_q;
      case (state_q)
         COMMAND: begin
            if (cmd_o && write) begin
               state_next = WRITE;
            end else if (cmd_o) begin
               state_next = READ;
            end
         end
         WRITE, READ: begin
            state_next = state_q;
         end
         default: begin
            state_next = COMMAND;
         end
      endcase
      if (cs_n_i) begin
         cnt_bit_next = '0;
         state_next   = COMMAND;
      end
   end

   // Data path. A complete word stays in the register: the next bit arrives two clocks later at the earliest.
   always_comb begin : p_data_next
      shift_next = shift_q;
      miso_next  = miso_q;
      if (take_o) begin
         {miso_next, shift_next} = rdata_i;
      end else if (rise && !last) begin
         shift_next = shifted;
      end
      if (cs_n_i || (rise && (state_q != READ))) begin
         miso_next = 1'b0;
      end else if (rise && !last) begin
         miso_next = shift_msb;
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         state_q   <= COMMAND;
         cnt_bit_q <= '0;
         sck_q     <= 1'b0;
         shift_q   <= '0;
         miso_q    <= 1'b0;
      end else begin
         state_q   <= state_next;
         cnt_bit_q <= cnt_bit_next;
         sck_q     <= sck_i;
         shift_q   <= shift_next;
         miso_q    <= miso_next;
      end
   end

   assign miso_o = miso_q;

endmodule
