// Manchester with a long sync, receiver. pin 0 = level after the comparator. The receive timer gives half a bit and restarts at every edge.
// Three equal halves are half a sync: they say where the bits begin. ev[0]: a sync, and the word starts again. ev[1]: its first half was low.
// A bit is its first half.
// Set MID halfway through a half bit. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_mid, input [1:0] pin_q,
   output restart, output rx_bit, output reg rx_valid, output rx_cut, output reg [1:0] ev);
   wire [3:0] n;  reg first, second;            // n: halves since the last edge. first: level of the first half
   wire three = rx_mid & n[1] & ~n[0];
   assign restart = pin_q[0] ^ pin[0], rx_bit = first, rx_cut = ev[0];
   fabric_counter #(.LIMIT(3), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(restart), .q(n), .tc());
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin first <= 0; second <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         if (rx_mid) begin second <= ~second & ~three; if (~second) first <= pin_q[0]; end
         rx_valid <= rx_mid & second & (first ^ pin_q[0]);   // equal halves are not a bit
         ev[0] <= three;
         if (three) ev[1] <= pin_q[0];
      end
endmodule
