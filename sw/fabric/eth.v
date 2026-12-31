// 10BASE-T line coding, both directions, 6 clocks per bit.
// Pin 0 data, lines 0 data and 1 drive. DIV 6, MID 3. Set tag[0] for data covered by CRC. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [1:0] line, output reg rx_bit, rx_valid, output crc_bit, crc_valid, output [0:0] ev);
   reg m;                                       // marks the middle of the bit, so the CRC is ready before the bit ends
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; m <= 0; end
      else        begin line <= {tx_act, tx_act & (tx_bit ^ tx_half)}; m <= tx_act & tx_half & tag[0]; end
   reg s;  wire [3:0] c;
   wire edge_seen = (s ^ pin_q[0]) & c[2];       // transitions closer than 5 clocks are bit boundaries, not data
   fabric_counter #(.LIMIT(7), .SAT(1)) u_c (.clk(clk), .rst_n(rst_n), .en(1'b1), .clr(edge_seen), .q(c), .tc(ev[0]));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin s <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         s <= pin_q[0];
         rx_valid <= edge_seen;
         if (edge_seen) rx_bit <= pin_q[0];
      end
   assign crc_bit = tx_act ? tx_bit : rx_bit, crc_valid = (m & ~tx_half) | (rx_valid & ~tx_act);
endmodule
