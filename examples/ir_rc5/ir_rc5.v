// RC-5, both directions. One bit of the line unit is one cycle of the 36 kHz carrier, and MID is its duty.
// Send: each bit of a word is half a bit of RC-5, 32 cycles long. Line 0: bursts of carrier, for the LED. Line 1: the
// same without carrier. Receive: one bit per cycle, 1 if the input was active at any time in it. So a burst reads as
// ones with its carrier and without it. tag[0]: the input is active high. LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [0:0] pin, input tx_bit, input tx_end, input tx_act, input tx_half, input rx_end,
   input [0:0] tag, output reg [1:0] line, output tx_stall, output rx_bit, output rx_valid);
   wire sixteen;
   reg second, seen;                         // second: cycles 16 to 31 of the half bit
   fabric_counter #(.LIMIT(15)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(), .tc(sixteen));
   wire active = pin[0] ~^ tag[0];
   assign tx_stall = ~(sixteen & second), rx_bit = seen | active, rx_valid = rx_end;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; second <= 0; seen <= 0; end
      else begin
         line <= {tx_act & tx_bit, tx_act & tx_bit & tx_half};
         second <= tx_act & (second ^ (tx_end & sixteen));
         seen <= ~rx_end & (seen | active);
      end
endmodule
