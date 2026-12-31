// HDLC, both directions at the same time: hdlc_tx and hdlc_rx in one block.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid, output rx_cut,
            output reg [1:0] ev);
   `PIN_Q
   wire [3:0] n;  wire six;
   lu_cnt #(.BITS(3), .LIMIT(5), .CLR_EN(1)) u_t (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_bit | tag[0]), .q(), .tc(tx_stall));
   lu_cnt #(.BITS(3), .LIMIT(6), .SAT(1), .CLR_EN(1)) u_r (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~pin[0]), .q(n), .tc(six));
   assign restart = pin_q[0] ^ pin[0], rx_cut = ev[0], rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= ~tx_act | (tx_bit & ~tx_stall);
         rx_valid <= rx_mid & ~(n[2] & n[0] & ~pin[0]);
         ev <= {rx_mid & six & pin[0], rx_mid & six & ~pin[0]};
      end
endmodule
