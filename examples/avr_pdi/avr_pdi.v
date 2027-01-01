// PDI programmer, bit layer. pin 0 = PDI_DATA. line 0 = PDI_DATA, line 1 = drive it, line 2 = PDI_CLK.
// The receive bit timer never stops and makes PDI_CLK: low until MID, then high. TXSYNC ties the transmitter to it, so
// the data changes with the falling edge. Between two words the data line is high.
// tag[0]: drive PDI_DATA. tag[1]: only until the end of this word, because the device answers two bits later.
// tag[2]: the clock runs. Without it PDI_CLK is high, from the next end of a bit on.
// A start bit needs a high bit before it, so a line that stays low is one bad frame and not many.
// Enable TXEN, RXEN, FABEN, TXSYNC. LSB first. RXNB: data, parity and one stop bit.
module fabric (
   input clk, input rst_n, input [0:0] pin_q, input tx_bit, input tx_half, input tx_act, input rx_end, input rx_last,
   input [2:0] tag,
   output reg [2:0] line, output rx_bit, output rx_valid);
   reg on, s0, s, last, busy;
   assign rx_bit = pin_q[0], rx_valid = s & busy;
   wire start = last & ~pin_q[0] & ~line[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 3'b100; on <= 0; s0 <= 0; s <= 0; last <= 0; busy <= 0; end
      else begin
         line <= {~(on & tx_half), tag[0] & (tx_act | ~tag[1]), ~tx_act | tx_bit};
         if (rx_end) on <= tag[2];
         s0 <= rx_end & on;
         s <= s0;                            // the level two clocks before PDI_CLK falls
         if (s) last <= pin_q[0];
         if (s) busy <= busy ? ~rx_last : start;
      end
endmodule
