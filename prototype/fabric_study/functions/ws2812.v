// Pulse-width code of WS2812 LEDs, both directions. The transmit timer gives a third of a bit: high, data, low.
// Receiver: the level at a fixed time after the rising edge.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid);
   `PIN_Q
   wire [3:0] ph;  wire third;  reg wait_mid;
   lu_cnt #(.BITS(2), .LIMIT(2)) u_ph (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(ph), .tc(third));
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
