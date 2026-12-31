// Glitch filter: the output follows the input after 15 equal samples in a row, taken with the receive timer.
// ev[0]: clean rising edge. ev[1]: clean falling edge.
// Pin 0 raw, line 0 filtered. DIV sets the sampling interval. Enable FABEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_end,
   output reg [0:0] line, output reg [1:0] ev);
   wire done;
   fabric_counter #(.LIMIT(15)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(pin[0] ~^ line[0]), .q(), .tc(done));
   wire flip = done & (pin[0] ^ line[0]);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; ev <= 0; end
      else begin
         line[0] <= line[0] ^ flip;
         ev <= {flip & line[0], flip & ~line[0]};
      end
endmodule
