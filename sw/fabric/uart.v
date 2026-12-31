// UART 8N1 without a thread per bit, both directions. The thread writes the start and stop bits in the word it sends.
// Receiver: start bit, eight data bits, stop bit. ev[0]: the stop bit was low.
// Pin 0 input, line 0 output. Sample halfway, LSB first, receive eight bits. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_mid, input [1:0] pin_q,
   output reg [0:0] line, output restart, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   wire [3:0] n;  wire nine;  reg busy;         // n = 0: start bit, 1 to 8: data, 9: stop bit
   fabric_counter #(.LIMIT(9), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~busy), .q(n), .tc(nine));
   assign restart = ~busy & ~pin[0], rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; busy <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= ~tx_act | tx_bit;
         busy <= busy ? ~(rx_mid & nine) : ~pin[0];
         rx_valid <= rx_mid & busy & ~nine & (n != 0);
         ev[0] <= rx_mid & nine & ~pin[0];
      end
endmodule
