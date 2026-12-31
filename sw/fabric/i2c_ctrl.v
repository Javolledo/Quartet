// I2C controller, bit layer. pin 0 = SCL, 1 = SDA. line 0 = SCL, 1 = SDA, 1 releases. The transmit timer gives a quarter of a bit:
// low, low with the new data, high, high. The third quarter lasts until the target lets the clock rise.
// tag[0] = 1: the data line turns over in the last quarter, so a 1 is a start and a 0 is a stop.
// ev[0]: another controller holds the data line low (or the target acknowledges).
// Use open drain on both lines. DIV sets a quarter bit. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [1:0] line, output tx_stall, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   wire [3:0] ph;  wire q4;
   fabric_counter #(.LIMIT(3)) u_ph (.clk(clk), .rst_n(rst_n), .en(tx_end & (pin[0] | ~ph[1])), .clr(1'b0), .q(ph), .tc(q4));
   assign tx_stall = ~(q4 & pin[0]), rx_bit = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 2'b11; rx_valid <= 0; ev <= 0; end
      else begin
         if (tx_act)              line[0] <= ph[1];
         if (tx_act & (|ph[1:0])) line[1] <= tx_bit ^ (tag[0] & q4);
         rx_valid <= tx_end & q4 & pin[0];
         ev[0] <= rx_valid & line[1] & ~rx_bit;
      end
endmodule
