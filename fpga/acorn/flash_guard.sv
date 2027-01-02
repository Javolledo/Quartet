// ----------------------------------------------------------------------------
// Module    : flash_guard
// Purpose   : stands between the chip and the configuration flash of the card, which must never be written. An order
//             goes on only if its first byte is 9F (identity), 05 (status) or 03 (read).
// Interface : cs_n_i, sck_i, mosi_i are pins of the chip, SPI mode 0. cs_n_o, sck_o, mosi_o go to the pads, which are
//             released while released_o is 1. on_i: the program wants the flash. eos_i: the FPGA has ended its start.
//             ready_o: the spare clocks are over. closed_o: there was a wrong order.
// Latency   : one clock to the pads.
//
// What the flash sees are flip-flops of this module, and the guard judges those, not the pins of the chip:
// - Each bit is compared before its rising edge goes out. The first bit that no allowed order has does not get its
//   edge: CS goes high instead, after 7 clocks at most. No order of the flash is shorter than 8.
// - mosi_o moves only when sck_o is low or falls, so it is stable for a clock before and after each rising edge.
// - cs_n_o never moves together with a rising edge of sck_o: a whole clock of the chip is between them.
// - After a wrong order CS stays high until the next load of the FPGA: closed_q has no reset.
// - The pads are released only when CS has been driven high for a whole clock or two, also in a reset: released_q has
//   none. A released CCLK rises by its pull-up, and that must not be a clock of the flash. If the clock stops, CS stays driven.
// - Every register has a value from the configuration on, before the first reset and the first clock.
// - STARTUPE2 swallows the first clocks after the configuration. SPARE clocks go out first, with CS high: else the
//   flash would count fewer bits than the guard, and 03 with its first clock lost begins like 06, write enable.
// ----------------------------------------------------------------------------
module flash_guard (
   input  logic clk,
   input  logic rst_n,
   input  logic on_i,
   input  logic eos_i,
   input  logic cs_n_i,
   input  logic sck_i,
   input  logic mosi_i,
   output logic cs_n_o,
   output logic sck_o,
   output logic mosi_o,
   output logic released_o,
   output logic ready_o,
   output logic closed_o
);

   localparam int unsigned N_ORDER = 3;
   localparam logic [8*N_ORDER-1:0] ORDERS = {8'h9F, 8'h05, 8'h03};

   localparam int unsigned CNT_W = 6;
   localparam logic [CNT_W-1:0] SPARE_FROM = 6'd8;    // clocks with CS driven high before the first spare one
   localparam logic [CNT_W-1:0] SPARE_TO   = 6'd48;   // 20 spare clocks of SCK; STARTUPE2 swallows 3
   localparam logic [CNT_W-1:0] GAP        = 6'd4;    // clocks of CS high between two orders, and before a release
   localparam logic [3:0]       BYTE_BITS  = 4'd8;

   typedef enum logic [2:0] {OFF, SPARE, IDLE, OPEN, LEAVE} state_e;

   state_e           state_next;
   state_e           state_q = OFF;
   logic [CNT_W-1:0] cnt_next;
   logic [CNT_W-1:0] cnt_q = '0;                      // clocks in SPARE, IDLE and LEAVE
   logic [3:0]       cnt_bit_next;
   logic [3:0]       cnt_bit_q = '0;                  // rising edges of this order that have gone out, 8 and more are 8
   logic [6:0]       first_next;
   logic [6:0]       first_q = '0;                    // their bits
   logic             cs_n_next, sck_next, mosi_next, released_next, closed_next;
   logic             cs_n_q = 1'b1, sck_q = 1'b0, mosi_q = 1'b0;
   logic [1:0]       high_q = '1;                     // CS at the last two clocks. No reset moves it
   logic             released_q = 1'b1;
   logic             closed_q = 1'b0;                 // nothing but the configuration clears it
   logic             rise, allowed;

   assign rise = sck_i && !sck_q;

   // The bit on mosi_q and those before it, against as many bits of each order.
   always_comb begin : p_allowed
      allowed = (cnt_bit_q == BYTE_BITS);
      for (int unsigned i = 0; i < N_ORDER; i++) begin
         if ((ORDERS[8*i +: 8] >> (BYTE_BITS - 4'd1 - cnt_bit_q)) == {first_q, mosi_q}) begin
            allowed = 1'b1;
         end
      end
   end

   always_comb begin : p_next
      state_next    = state_q;
      cnt_next      = cnt_q;
      cnt_bit_next  = cnt_bit_q;
      first_next    = first_q;
      cs_n_next     = 1'b1;
      sck_next      = 1'b0;
      mosi_next     = mosi_q;
      released_next = 1'b0;
      closed_next   = closed_q;
      case (state_q)
         SPARE: begin
            cnt_next = cnt_q + CNT_W'(1);
            sck_next = (cnt_q >= SPARE_FROM) && cnt_q[0];
            if (cnt_q == SPARE_TO) begin
               state_next = IDLE;
               cnt_next   = '0;
            end
         end
         IDLE: begin
            cnt_bit_next = '0;
            first_next   = '0;
            if (!on_i) begin
               state_next = LEAVE;
               cnt_next   = '0;
            end else if (cs_n_i) begin
               cnt_next = (cnt_q == GAP) ? GAP : cnt_q + CNT_W'(1);
            end else if ((cnt_q == GAP) && !sck_i && !closed_q) begin
               state_next = OPEN;
               cs_n_next  = 1'b0;
               mosi_next  = mosi_i;
            end else begin
               cnt_next = '0;                         // an order that began too early does not go out at all
            end
         end
         OPEN: begin
            cs_n_next = 1'b0;
            sck_next  = sck_i;
            cnt_next  = '0;
            if (cs_n_i || !on_i) begin
               state_next = IDLE;
               cs_n_next  = 1'b1;
               sck_next   = sck_q;                    // not both at once
            end else if (rise && !allowed) begin
               state_next  = IDLE;
               cs_n_next   = 1'b1;
               sck_next    = 1'b0;
               closed_next = 1'b1;
            end else if (rise && (cnt_bit_q != BYTE_BITS)) begin
               cnt_bit_next = cnt_bit_q + 4'd1;
               first_next   = {first_q[5:0], mosi_q};
            end else if (!sck_i) begin
               mosi_next = mosi_i;
            end
         end
         LEAVE: begin
            cnt_next = cnt_q + CNT_W'(1);
            if (cnt_q == GAP) begin
               state_next = OFF;
            end
         end
         default: begin                               // OFF
            state_next    = OFF;
            cnt_next      = '0;
            released_next = 1'b1;
            if (on_i && eos_i) begin
               state_next    = SPARE;
               released_next = 1'b0;
            end
         end
      endcase
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         state_q   <= OFF;
         cnt_q     <= '0;
         cnt_bit_q <= '0;
         first_q   <= '0;
         cs_n_q    <= 1'b1;
         sck_q     <= 1'b0;
         mosi_q    <= 1'b0;
      end else begin
         state_q   <= state_next;
         cnt_q     <= cnt_next;
         cnt_bit_q <= cnt_bit_next;
         first_q   <= first_next;
         cs_n_q    <= cs_n_next;
         sck_q     <= sck_next;
         mosi_q    <= mosi_next;
      end
   end

   // Without a reset.
   always_ff @(posedge clk) begin : p_keep
      closed_q   <= closed_next;
      high_q     <= {high_q[0], cs_n_next};
      released_q <= released_next && (released_q || (&high_q));
   end

   assign cs_n_o     = cs_n_q;
   assign sck_o      = sck_q;
   assign mosi_o     = mosi_q;
   assign released_o = released_q;
   assign ready_o    = (state_q == IDLE) || (state_q == OPEN);
   assign closed_o   = closed_q;

endmodule
