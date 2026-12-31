// Two-wire return-to-zero receiver. pin 0 = pulse of a one, pin 1 = pulse of a zero. A pulse must still be there at rx_mid, so spikes are ignored.
// ev[0]: four periods of the timer without pulses, the gap between words, and the word is closed. ev[1]: the word had wrong parity.
// Set MID inside a pulse and DIV to one bit. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_mid, input rx_end, input [1:0] pin_q,
   output restart, output reg rx_bit, rx_valid, output rx_cut, output reg [1:0] ev);
   reg armed, odd, idle;  wire gap;
   wire up = (pin[0] & ~pin_q[0]) | (pin[1] & ~pin_q[1]);
   fabric_counter #(.LIMIT(3), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(restart), .q(), .tc(gap));
   assign restart = up, rx_cut = ev[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin rx_bit <= 0; rx_valid <= 0; armed <= 0; odd <= 0; idle <= 0; ev <= 0; end
      else begin
         armed <= up | (armed & ~rx_mid);
         rx_bit <= pin_q[0];
         rx_valid <= armed & rx_mid & (pin_q[0] ^ pin_q[1]);
         idle <= gap;
         odd <= ~gap & (odd ^ (rx_valid & rx_bit));
         ev <= {gap & ~idle & ~odd, gap & ~idle};
      end
endmodule
