// 1-Wire controller. The transmit timer gives one unit. pin 0 reads the bus, line 0 = 1 releases it (open drain).
// Without tag: a slot of 11 units per bit. Low in unit 0, and to send a zero until one clock before the end of unit 8.
// That clock and the last two units are the recovery: overdrive wants 2 us, and a slow pull-up takes its part of it.
// The bus is read MID clocks into unit 1. To read, send ones.
// With tag[0]: one unit per bit, as written. That makes the reset pulse and reads the presence pulse.
// LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act, input tx_half, input [0:0] tag,
   input [0:0] pin_q, output reg [0:0] line, output tx_stall, output rx_bit, output reg rx_valid);
   wire [3:0] n;  wire last;  reg half;
   fabric_counter #(.LIMIT(10)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(n), .tc(last));
   wire unit0 = (n == 0), unit1 = (n == 1), recovery = n[3] & (n[1] | n[0] | tx_end);
   wire slot_level = recovery | (tx_bit & ~unit0);
   wire middle = half & ~tx_half;
   assign tx_stall = ~tag[0] & ~last, rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; half <= 0; rx_valid <= 0; end
      else begin
         line[0] <= ~tx_act | (tag[0] ? tx_bit : slot_level);
         half <= tx_half;
         rx_valid <= middle & (tag[0] | unit1);
      end
endmodule
