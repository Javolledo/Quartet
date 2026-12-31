// Miller (delay) code. A one has an edge in the middle. Two zeros have an edge between them.
// Receiver: the receive timer runs at half a bit and restarts at every edge. Four halves without an edge only happen in 1-0-1,
// and that tells which half is which. ev[0] marks it.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output restart, output reg rx_bit, rx_valid, output reg [0:0] ev);
   `PIN_Q
   reg last, z, h, ph;  wire three;          // z: the previous bit was a zero. h: level of the previous half
   wire first = last ^ (z & ~tx_bit);
   assign restart = pin_q[0] ^ pin[0];
   lu_cnt #(.BITS(2), .LIMIT(3), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(restart), .q(), .tc(three));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; last <= 0; z <= 0; h <= 0; ph <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= tx_half ? first : first ^ tx_bit;
         if (tx_end) begin last <= first ^ tx_bit; z <= ~tx_bit; end
         if (rx_mid) begin h <= pin_q[0]; rx_bit <= pin_q[0] ^ h; end
         ev[0] <= three & rx_mid;
         ph <= ev[0] | (ph ^ rx_mid);
         rx_valid <= rx_mid & ph;
      end
endmodule
