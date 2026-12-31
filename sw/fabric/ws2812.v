// Pulse-width code of WS2812 LEDs, both directions. The transmit timer gives a third of a bit: high, data, low.
// Receiver: the level at a fixed time after the rising edge.
// Pin 0 input, line 0 output. Enable FABEN. For TXEN use DIV of 1/3 bit. For RXEN use one bit and MID halfway.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid, input [1:0] pin_q,
   output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid);
   wire [3:0] ph;  wire third;  reg wait_mid;
   fabric_counter #(.LIMIT(2)) u_ph (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(ph), .tc(third));
   assign tx_stall = ~third;
   assign restart = pin[0] & ~pin_q[0], rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; wait_mid <= 0; rx_valid <= 0; end
      else begin
         line[0] <= tx_act & ~third & (tx_bit | ~ph[0]);
         wait_mid <= restart | (wait_mid & ~rx_mid);
         rx_valid <= rx_mid & wait_mid;
      end
endmodule
