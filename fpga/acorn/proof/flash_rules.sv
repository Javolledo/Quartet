// What guard.py proves of flash_guard.sv: for any inputs, any number of clocks and a reset at any moment, bad_o,
// which is rule number RULE, is never 1. The flash is here a counter of the rising edges that it gets while CS is low, at the pads. The list
// of orders is written again, apart from the one of the guard.
module flash_rules #(
   parameter int RULE = 0
) (
   input  logic       clk,
   input  logic       rst_n,
   input  logic       on,
   input  logic       eos,
   input  logic       cs_n_in,
   input  logic       sck_in,
   input  logic       mosi_in,
   input  logic [3:0] lost_in,             // clocks that STARTUPE2 swallows: any number from 0 to 15
   output logic       bad_o
);

   logic       begun = 1'b0;               // the first clock is in reset
   logic       cs_n, sck, mosi, released, ready, closed;
   logic       reset_q = 1'b1, cs_n_q = 1'b1, sck_q = 1'b0, mosi_q = 1'b0, closed_before = 1'b0;
   logic [3:0] lost_q = '0, gone_q = '0, edges_q = '0;
   logic [7:0] byte_q = '0;
   logic [2:0] high_q = '0;                // clocks since CS went up, at most 7
   logic       rise, real_rise, reset;
   logic [6:0] bad;

   flash_guard u_guard (
      .clk(clk), .rst_n(rst_n && begun), .on_i(on), .eos_i(eos), .cs_n_i(cs_n_in), .sck_i(sck_in), .mosi_i(mosi_in),
      .cs_n_o(cs_n), .sck_o(sck), .mosi_o(mosi), .released_o(released), .ready_o(ready), .closed_o(closed)
   );

   // A reset moves everything at once, and lets go of the pads: only then rule 4 does not count. It makes no rising edge.
   assign reset     = !(rst_n && begun);
   assign rise      = sck && !sck_q && !released;
   assign real_rise = rise && (gone_q == lost_q);

   always_ff @(posedge clk) begin
      begun         <= 1'b1;
      reset_q       <= reset;
      if (!begun) lost_q <= lost_in;
      cs_n_q        <= cs_n;
      sck_q         <= sck;
      mosi_q        <= mosi;
      closed_before <= closed;
      if (begun && rise && (gone_q != lost_q)) gone_q <= gone_q + 4'd1;
      if (!cs_n) high_q <= '0;
      else if (high_q != '1) high_q <= high_q + 3'd1;
      if (cs_n) begin
         edges_q <= '0;
         byte_q  <= '0;
      end else if (real_rise && (edges_q != 4'd8)) begin
         edges_q <= edges_q + 4'd1;
         byte_q  <= {byte_q[6:0], mosi};
      end
   end

   always_comb begin
      bad = '0;
      // 0: a whole first byte reached the flash and is not identity, status or read
      bad[0] = (edges_q == 4'd8) && !((byte_q == 8'd159) || (byte_q == 8'd5) || (byte_q == 8'd3));
      // 1: the data moved together with a rising edge: it has to keep still for a whole clock before and after it
      bad[1] = rise && (mosi != mosi_q);
      // 2: CS moved together with a rising edge: there has to be a whole clock between them
      bad[2] = rise && (cs_n != cs_n_q);
      // 3: CS low after a wrong order, or a wrong order forgotten
      bad[3] = begun && ((closed && !cs_n) || (closed_before && !closed));
      // 4: pads released with CS low, or in the clock after it was low
      bad[4] = begun && released && !reset && !reset_q && (!cs_n || !cs_n_q);
      // 5: CS low and STARTUPE2 has not swallowed all its clocks
      bad[5] = begun && !cs_n && (gone_q != lost_q);
      // 6: CS low again after less than 4 clocks
      bad[6] = begun && !cs_n && cs_n_q && (high_q < 3'd4);
      if (!begun) bad = '0;
   end

   assign bad_o = bad[RULE];

endmodule
