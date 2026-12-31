// HDLC, both directions at the same time: hdlc_tx and hdlc_rx in one block.
// Pin 0 input, line 0 output. Sample halfway through a bit. Tag bit 0 disables stuffing. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid, input [3:0] tag, input [1:0] pin_q,
   output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid, output rx_cut,
            output reg [1:0] ev);
   wire [3:0] n;  wire six;
   reg [2:0] ones;
   assign tx_stall = ones == 5;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) ones <= 0;
      else if (tx_end) ones <= (~tx_bit | tag[0] | tx_stall) ? 0 : ones + 1'b1;
   fabric_counter #(.LIMIT(6), .SAT(1), .CLR_EN(1)) u_r (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~pin[0]), .q(n), .tc(six));
   assign restart = pin_q[0] ^ pin[0], rx_cut = ev[0], rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= ~tx_act | (tx_bit & ~tx_stall);
         rx_valid <= rx_mid & ~(n[2] & n[0] & ~pin[0]);
         ev <= {rx_mid & six & pin[0], rx_mid & six & ~pin[0]};
      end
endmodule
