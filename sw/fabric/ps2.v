// PS/2 host, both directions. pin 0 = clock, 1 = data. line 0 = data, 1 releases. The keyboard gives the clock.
// The clock passes a filter of three equal samples, taken with the receive timer. A long pause (tag[0], from the thread) starts a new word.
// Set DIV to the filter interval and shift LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_end, input [3:0] tag, input [1:0] pin_q,
   output reg [0:0] line, output rx_bit, output reg rx_valid, output tx_stall, rx_cut);
   reg a, b, c, c1;                             // two old samples, filtered clock and its previous value
   assign tx_stall = ~(c1 & ~c), rx_cut = tag[0], rx_bit = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin a <= 0; b <= 0; c <= 0; c1 <= 0; line <= 1; rx_valid <= 0; end
      else begin
         if (rx_end) begin
            a <= pin[0]; b <= a;
            c <= (a & b & pin[0]) | (c & (a | b | pin[0]));
            c1 <= c;                             // so an edge lasts one sample, with one rx_end and one tx_end inside
         end
         line[0] <= ~tx_act | tx_bit;
         rx_valid <= rx_end & c1 & ~c;
      end
endmodule
