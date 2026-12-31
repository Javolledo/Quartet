// CAN 2.0 bit layer in one unit: synchronisation, stuffing in both directions, arbitration and stuff error. Needs TXSYNC.
// pin 0 = bus, line 0 = bus, 1 = recessive. tag[0] = 1 from the start of frame to the CRC delimiter, 0 = no stuffing.
// The transmitter hears itself, so one counter over the received bits serves both directions.
// Every edge to dominant restarts the bit, without the limit of the standard (SJW). Two are left out: the edges that we make, and the
// early ones while we send, because a restart before rx_end would lose the bit.
// ev[0]: a recessive bit was overwritten (arbitration lost, or acknowledge). ev[1]: six equal bits.
// Use one bit per period and sample late in the bit. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_half, input tx_act, input rx_mid, input rx_end, input [3:0] tag, input [1:0] pin_q,
   output reg [0:0] line, output reg rx_bit, rx_valid, output tx_stall, restart, output [1:0] ev);
   reg busy, lost, bad;  wire five;
   wire s = pin_q[0];
   wire same = (s == rx_bit);
   wire follow = line[0] & (tx_half | ~tx_act | lost);
   assign restart = s & ~pin[0] & follow;
   assign tx_stall = five;
   assign ev = {bad, lost};
   fabric_counter #(.LIMIT(4), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~same | ~busy), .q(), .tc(five));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin busy <= 0; lost <= 0; bad <= 0; line <= 1; rx_bit <= 1; rx_valid <= 0; end
      else begin
         busy <= tag[0] & (busy | (s & ~pin[0]));
         lost <= tx_act & (lost | (rx_mid & line[0] & ~s));
         bad  <= rx_mid & five & same;
         if (rx_mid) rx_bit <= s;
         rx_valid <= rx_mid & ~five & busy;     // so the first word starts with the start bit
         if (rx_end) line[0] <= ~tx_act | lost | (five ? ~rx_bit : tx_bit);
      end
endmodule
