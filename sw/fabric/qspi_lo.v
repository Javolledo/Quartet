// Quad SPI, transmit only, in two units, because a unit has four lines. This one makes the clock and the two low data lines.
// line 0, 1 = data, 2 = clock. The other unit sees line 2 through its PSEL. Each word goes MSB first, two bits per clock.
// The transmit timer gives a bit, so the clock has half its speed.
// Choose a bit period of at least two clocks. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end,
   output reg [2:0] line);
   reg ph, b;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; ph <= 0; b <= 0; end
      else begin
         if (tx_end) begin ph <= ~ph; b <= tx_bit; end
         if (tx_end & ph) line[1:0] <= {b, tx_bit};
         line[2] <= ph ^ tx_end;                // falls when the data changes, and rises half a period later
      end
endmodule
