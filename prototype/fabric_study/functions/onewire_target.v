// Held-out function. 1-Wire device: a slot starts at the falling edge. The bus is sampled at rx_mid, and a zero is sent by holding the
// bus low until then. Needs TXSYNC, and DIV shorter than a slot: the slot ends at rx_end. line 0: 1 releases. ev[0]: the bus was low for eight periods of the timer, a reset.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   `PIN_Q
   reg armed;  wire eighth;
   lu_cnt #(.BITS(3), .LIMIT(7), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(pin[0]), .q(), .tc(eighth));
   assign restart = pin_q[0] & ~pin[0] & ~armed;
   assign tx_stall = ~armed, rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; armed <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         armed <= restart | (armed & ~rx_end);
         line[0] <= restart ? ~tx_act | tx_bit : line[0] | rx_mid;
         rx_valid <= rx_mid & armed;
         ev[0] <= eighth;
      end
endmodule
