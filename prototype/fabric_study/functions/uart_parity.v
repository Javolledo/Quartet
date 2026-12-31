// Held-out function. UART 8E1: ev[0] = the stop bit was low, ev[1] = wrong parity. The thread writes start, parity and stop when it sends.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output restart, output rx_bit, output reg rx_valid, output reg [1:0] ev);
   `PIN_Q
   wire [3:0] n;  wire ten;  reg busy, odd;     // n = 0: start bit, 1 to 8: data, 9: parity, 10: stop bit
   lu_cnt #(.BITS(4), .LIMIT(10), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~busy), .q(n), .tc(ten));
   assign restart = ~busy & ~pin[0], rx_bit = pin_q[0];
   wire nine = n[3] & n[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; busy <= 0; odd <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= ~tx_act | tx_bit;
         busy <= busy ? ~(rx_mid & ten) : ~pin[0];
         odd <= busy & (odd ^ (rx_mid & pin[0]));
         rx_valid <= rx_mid & busy & (n != 0) & ~nine & ~ten;
         ev <= {rx_mid & nine & (odd ^ pin[0]), rx_mid & ten & ~pin[0]};
      end
endmodule
