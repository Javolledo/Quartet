// I3C controller, writes in SDR mode. line 0 = SCL, 1 = SDA, 2 = drive SDA high too (push-pull). pin 1 = SDA. The transmit timer gives a bit.
// tag[0] = 1: SCL stays high and SDA turns over in the middle: a start (bit 1) or a stop (bit 0, after a normal bit at 0). tag[1] = 1: open drain, for the address and its acknowledge.
// tag[2] = 1: the bit is the odd parity of the last eight (the T bit, a word of one bit). ev[0]: SDA was low at the end of a bit that we released.
// Set MID halfway through the bit and send MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [2:0] line, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   reg odd, h;
   wire b = tag[2] ? odd : tx_bit;
   assign rx_bit = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 3'b011; odd <= 1; h <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         h <= tx_half;                          // SCL is low in the first half, and SDA changes one clock after it falls
         if (tx_act) line[0] <= ~tx_half | tag[0];
         if (tx_act & (h | tag[0])) line[1] <= b ^ (tag[0] & ~tx_half);
         line[2] <= tx_act & ~tag[1];
         if (tx_end) odd <= tag[2] | tag[1] | (odd ^ tx_bit);
         rx_valid <= tx_end;
         ev[0] <= tx_end & line[1] & ~pin_q[1];
      end
endmodule
