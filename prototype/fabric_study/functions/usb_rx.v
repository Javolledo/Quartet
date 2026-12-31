// USB receiver line coding: clock recovery, NRZI decoder and removal of stuffed bits. From ../fabric/usb_rx.v.
module fab (`FABRIC_INPUTS, output restart, output reg rx_bit, rx_valid);
   `PIN_Q
   reg p;  wire six;
   assign restart = pin_q[0] ^ pin[0];
   wire b = (pin_q[0] == p);
   lu_cnt #(.BITS(3), .LIMIT(6), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~b), .q(), .tc(six));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin p <= 1; rx_bit <= 0; rx_valid <= 0; end
      else begin
         rx_valid <= rx_mid & ~six;
         if (rx_mid) begin p <= pin_q[0]; rx_bit <= b; end
      end
endmodule
