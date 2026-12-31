// USB receiver line coding: clock recovery, NRZI decoder and removal of stuffed bits.
module fab (`FABRIC_INPUTS, output rx_restart, output reg rx_bit, rx_valid);
   reg s, p;  reg [2:0] n;
   assign rx_restart = s ^ pin[0];
   wire b = (s == p);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin s <= 1; p <= 1; n <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         s <= pin[0];
         rx_valid <= rx_mid & (n != 3'd6);
         if (rx_mid) begin p <= s; rx_bit <= b; n <= b ? n + 3'd1 : 3'd0; end
      end
endmodule
