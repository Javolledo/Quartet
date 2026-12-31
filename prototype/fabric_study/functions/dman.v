// Differential Manchester (IEEE 802.5): an edge in the middle of every bit and another at the start of a zero.
// Receiver: rx_mid is set at 3/4 of a bit after the last main edge. A second edge before it is the optional one.
// ev[0]: no main edge until rx_end, so the line is quiet or breaks the code (preambles of S/PDIF).
module fab (`FABRIC_INPUTS, output reg [1:0] line, output restart, output reg rx_bit, rx_valid, output reg [0:0] ev);
   `PIN_Q
   reg last, open, two;                      // last: level at the end of the previous bit
   wire first = last ^ ~tx_bit;
   wire edge_seen = pin_q[0] ^ pin[0];
   assign restart = edge_seen & open;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; last <= 0; open <= 0; two <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line <= {tx_act, tx_act & (tx_half ? first : last ^ tx_bit)};
         if (tx_end) last <= last ^ tx_bit;
         open <= ~edge_seen & (open | rx_mid);
         two <= ~restart & (two | edge_seen);
         rx_valid <= rx_mid & ~open;
         rx_bit <= ~two;
         ev[0] <= rx_end & open;
      end
endmodule
