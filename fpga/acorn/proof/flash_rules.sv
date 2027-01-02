// What guard.py proves of flash_guard.sv: for any inputs, any number of clocks from the configuration on, and a reset at
// any moment or never, bad_o, which is rule number RULE, is never 1. The flash is here a counter of the rising edges that it gets while CS is low, at the pads. The list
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

   logic       begun = 1'b0;               // 0 in the first clock after the configuration
   logic       asked = 1'b0;               // the program has wanted the flash
   logic       ended = 1'b0;               // the FPGA has ended its start
   logic       cs_n, sck, mosi, released, ready, closed;
   logic       cs_n_q = 1'b1, cs_n_q2 = 1'b1, sck_q = 1'b0, mosi_q = 1'b0, closed_before = 1'b0;
   logic [3:0] lost_q = '0, gone_q = '0, edges_q = '0;
   logic [7:0] byte_q = '0;
   logic [2:0] high_q = '0;                // clocks since CS went up, at most 7
   logic       rise, real_rise;
   logic [8:0] bad;

   flash_guard u_guard (
      .clk(clk), .rst_n(rst_n), .on_i(on), .eos_i(eos), .cs_n_i(cs_n_in), .sck_i(sck_in), .mosi_i(mosi_in),
      .cs_n_o(cs_n), .sck_o(sck), .mosi_o(mosi), .released_o(released), .ready_o(ready), .closed_o(closed)
   );

   assign rise      = sck && !sck_q && !released;
   assign real_rise = rise && (gone_q == lost_q);

   always_ff @(posedge clk) begin
      begun         <= 1'b1;
      asked         <= asked || on;
      ended         <= ended || eos;
      if (!begun) lost_q <= lost_in;
      cs_n_q        <= cs_n;
      cs_n_q2       <= cs_n_q;
      sck_q         <= sck;
      mosi_q        <= mosi;
      closed_before <= closed;
      if (rise && (gone_q != lost_q)) gone_q <= gone_q + 4'd1;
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
      bad[3] = (closed && !cs_n) || (closed_before && !closed);
      // 4: pads released with CS low, or before it was high for two clocks here. A reset comes at any moment of a clock,
      //    and here it counts from the beginning of that clock: of the two, only the second is surely a whole one
      bad[4] = released && (!cs_n || !cs_n_q || !cs_n_q2);
      // 5: CS low and STARTUPE2 has not swallowed all its clocks
      bad[5] = !cs_n && (!begun || (gone_q != lost_q));
      // 6: CS low again after less than 4 clocks
      bad[6] = !cs_n && cs_n_q && (high_q < 3'd4);
      // 7: pads driven, CS low or a clock before the program wanted the flash for the first time
      bad[7] = !asked && (!released || !cs_n || sck);
      // 8: the same before the end of the start of the FPGA: STARTUPE2 would take its clocks from the first order, not from the spare ones
      bad[8] = !ended && (!released || !cs_n || sck);
   end

   assign bad_o = bad[RULE];

endmodule
