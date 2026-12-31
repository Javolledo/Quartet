// SPI target, the four modes chosen by the thread: tag[0] = CPOL, tag[1] = CPHA. pin 0 = clock, 1 = data in, 2 = select, active low.
// Both phases shift at the trailing edge. With CPHA = 1 the output waits for the leading edge. A deselected target
// releases its output (line 1) and starts a new word.
// Line 0 data out. Use DIV 1. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input [3:0] tag, input [1:0] pin_q,
   output reg [1:0] line, output rx_bit, output reg rx_valid, output tx_stall, rx_cut);
   wire now = pin[0] ^ tag[0], c = pin_q[0] ^ tag[0], lead = now & ~c, trail = ~now & c;
   assign tx_stall = ~trail | pin[2], rx_cut = pin[2], rx_bit = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; rx_valid <= 0; end
      else begin
         line[1] <= ~pin[2];
         if (~tag[1] | lead) line[0] <= tx_bit;
         rx_valid <= ~pin[2] & (tag[1] ? trail : lead);
      end
endmodule
