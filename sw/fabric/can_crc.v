// CAN 2.0, everything that one unit can do for a controller: can.v and the CRC. Needs TXSYNC. pin 0 = bus, line 0 = bus, 1 = recessive.
// The line changes one clock after rx_end, together with the bit of the shifter. So the CRC always comes from the bits heard, it is
// complete when the CRC word is loaded, and it is still right after losing the arbitration.
// tag[0] = 1 from the start of frame to the end of the CRC, 0 = no stuffing. tag[1] = 1 while the CRC is sent.
// ev[0]: a recessive bit was overwritten (arbitration lost, or acknowledge). ev[1]: six equal bits.
// Use one bit per period, MSB first, with polynomial 0x8B320000 and zero seed. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_half, input tx_act, input rx_mid, input rx_end, input [3:0] tag, input [1:0] pin_q,
   output reg [0:0] line, output reg rx_bit, rx_valid, output tx_stall, restart, output [1:0] ev, output crc_bit, crc_valid);
   reg busy, lost, bad, go, stuff;  wire five;  // go: first clock of a bit. stuff: this bit is an inserted one
   wire s = pin_q[0];
   wire same = (s == rx_bit);
   wire follow = line[0] & (tx_half | ~tx_act | lost);
   assign restart = s & ~pin[0] & follow;
   assign tx_stall = five;
   assign ev = {bad, lost};
   assign crc_bit = rx_bit, crc_valid = rx_valid & ~tag[1];
   fabric_counter #(.LIMIT(4), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~same | ~busy), .q(), .tc(five));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin busy <= 0; lost <= 0; bad <= 0; go <= 0; stuff <= 0; line <= 1; rx_bit <= 1; rx_valid <= 0; end
      else begin
         busy <= tag[0] & (busy | (s & ~pin[0]));
         lost <= tx_act & (lost | (rx_mid & line[0] & ~s));
         bad  <= rx_mid & five & same;
         if (rx_mid) rx_bit <= s;
         rx_valid <= rx_mid & ~five & busy;
         go <= rx_end;  stuff <= five;
         if (go) line[0] <= ~tx_act | lost | (stuff ? ~line[0] : tx_bit);
      end
endmodule
