// Quadrature decoder, four steps per period. pin 0 = A, 1 = B, 2 = index. Each step goes to the thread as one bit, 1 = forward.
// ev[0]: both inputs changed at once, a step was missed. ev[1]: index.
// Use one received bit per step. No timer needed. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
   output reg rx_bit, rx_valid, output reg [1:0] ev);
   reg z;
   wire a = pin_q[0], b = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin z <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         z <= pin[2];
         rx_valid <= (a ^ pin[0]) ^ (b ^ pin[1]);
         rx_bit <= pin[0] ^ b;
         ev <= {pin[2] & ~z, (a ^ pin[0]) & (b ^ pin[1])};
      end
endmodule
