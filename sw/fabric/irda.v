// IrDA SIR: a zero is a pulse of 3/16 of a bit. Both directions of a UART frame. The transmit timer gives 1/16 of a bit.
// Receiver: a pulse (active low, from the transceiver) becomes a zero that lasts until the sample point of the bit.
// Pin 0 input, line 0 pulse. Enable FABEN. For TXEN set DIV to 1/16 bit. For RXEN use a full bit and MID halfway.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid, input [1:0] pin_q,
   output reg [0:0] line, output tx_stall, restart, output reg rx_bit, rx_valid);
   wire [3:0] n;  wire end16;  reg zero;
   fabric_counter #(.LIMIT(15)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(n), .tc(end16));
   assign tx_stall = ~end16;
   assign restart = pin_q[0] & ~pin[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; zero <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         line[0] <= tx_act & ~tx_bit & n[3] & ~n[2] & ~(n[1] & n[0]);
         zero <= restart | (zero & ~rx_mid);
         rx_bit <= ~zero;
         rx_valid <= rx_mid;
      end
endmodule
