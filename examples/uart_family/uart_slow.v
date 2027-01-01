// UART for the rates that the divider of the line unit cannot reach: a bit is 16 periods of DIV, counted in the eFPGA.
// 1,200 to 38,400 baud at 60 MHz. One direction at a time, because there is one counter. pin 0 = rx, line 0 = tx,
// line 1 = the chip is sending (for a one-wire bus). tag[0]: the line is inverted (idle low).
module fabric (
   input clk, input rst_n, input [0:0] pin, input tx_bit, input tx_end, input tx_act, input rx_end, input rx_last,
   input [0:0] tag, input [0:0] pin_q,
   output reg [1:0] line, output restart, output rx_bit, output reg rx_valid, output tx_stall);
   reg busy, started, seen;                  // started: the start bit has passed
   wire [3:0] ticks; wire full;
   wire now = pin[0] ^ tag[0], before = pin_q[0] ^ tag[0];
   wire sample = ticks[3] & ~seen;           // 8 ticks after the start edge, then every 16
   assign restart = ~busy & ~tx_act & before & ~now, rx_bit = before, tx_stall = ~full;
   fabric_counter #(.LIMIT(15), .CLR_EN(0)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_act ? tx_end : rx_end),
      .clr(~tx_act & ~busy), .q(ticks), .tc(full));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; busy <= 0; started <= 0; seen <= 0; rx_valid <= 0; end
      else begin
         line[0] <= (~tx_act | tx_bit) ^ tag[0];
         line[1] <= tx_act;
         seen <= ticks[3];
         started <= busy & (started | sample);
         // a start bit that is back at idle in its middle was a glitch
         busy <= busy ? ~(sample & (started ? rx_last : now)) : restart;
         rx_valid <= sample & busy & started;
      end
endmodule
