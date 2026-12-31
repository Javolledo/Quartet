// MLT-3 (100BASE-TX line code): a one moves to the next of 0, +, 0, -. line 0 = plus, 1 = minus. pin 0 = plus, 1 = minus.
// Set DIV to a bit and sample halfway. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input rx_mid, input [1:0] pin_q,
   output reg [1:0] line, output restart, output reg rx_bit, rx_valid);
   reg neg, p;                                  // neg: sign of the next pulse
   wire lvl = pin[0] | pin[1], s = pin_q[0] | pin_q[1];
   assign restart = s ^ lvl;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; neg <= 0; p <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         if (tx_end & tx_bit) begin line <= (|line) ? 2'b00 : {neg, ~neg}; neg <= neg ^ (|line); end
         if (rx_mid) begin p <= s; rx_bit <= s ^ p; end
         rx_valid <= rx_mid;
      end
endmodule
