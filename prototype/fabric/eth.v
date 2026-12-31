// 10BASE-T line coding, both directions, 6 clocks per bit: Manchester encoder, Manchester decoder,
// CRC over the bits sent while vpin[0] = 1 or over the bits received, and an event when the line goes quiet.
module fab (`FABRIC_INPUTS, output reg [1:0] line, output reg rx_bit, rx_valid, output crc_bit, crc_valid, output [0:0] ev);
   reg m;                                       // marks the middle of the bit, so the CRC is ready before the bit ends
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; m <= 0; end
      else        begin line <= {tx_act, tx_act & (tx_bit ^ tx_half)}; m <= tx_act & tx_half & vpin[0]; end
   reg [1:0] s;  reg [2:0] c;
   wire edge_seen = (s[1] ^ s[0]) & c[2];       // transitions closer than 5 clocks are bit boundaries, not data
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin s <= 0; c <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         s <= {s[0], pin[0]};
         rx_valid <= edge_seen;
         if (edge_seen) rx_bit <= s[0];
         c <= edge_seen ? 3'd0 : (c == 3'd7) ? c : c + 3'd1;
      end
   assign crc_bit = tx_act ? tx_bit : rx_bit, crc_valid = (m & ~tx_half) | (rx_valid & ~tx_act);
   assign ev[0] = (c == 3'd7);
endmodule
