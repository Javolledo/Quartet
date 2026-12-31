// 1-Wire controller, one slot per bit. The transmit timer gives 6.5 us: a slot is 11 of them. line 0: 1 releases the bus.
// Low in the first, and up to the tenth to send a zero. The bus is sampled at the end of the second. To read, send ones.
// Pin 0 reads the bus. Use open drain, LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act, input [1:0] pin_q,
   output reg [0:0] line, output tx_stall, output rx_bit, output reg rx_valid);
   wire [3:0] n;  wire tenth;
   fabric_counter #(.LIMIT(10)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(n), .tc(tenth));
   assign tx_stall = ~tenth;
   wire first = (n == 0);
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; rx_valid <= 0; end
      else begin
         line[0] <= ~tx_act | tenth | (tx_bit & ~first);
         rx_valid <= tx_end & (n == 1);
      end
endmodule
