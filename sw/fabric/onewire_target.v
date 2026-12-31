// 1-Wire device: a slot starts at the falling edge. The bus is sampled at rx_mid, and a zero is sent by holding the
// bus low until then. Needs TXSYNC, and DIV shorter than a slot: the slot ends at rx_end. line 0: 1 releases. ev[0]: the bus was low for eight periods of the timer, a reset.
// Pin 0 reads the bus. Use open drain, LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_mid, input rx_end, input [1:0] pin_q,
   output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   reg armed;  wire eighth;
   fabric_counter #(.LIMIT(7), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(pin[0]), .q(), .tc(eighth));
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
