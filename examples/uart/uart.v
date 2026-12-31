// UART receiver and transmitter. pin 0 = rx, line 0 = tx. The thread builds the frame it sends and checks the one
// it receives, so RXNB sets the frame length and one design serves every format.
// tag[0]: DIV is half a bit. The 12-bit divider alone cannot go below 14,649 baud at 60 MHz.
module fabric (
   input clk, input rst_n, input [0:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid,
   input rx_end, input rx_last, input [0:0] tag, input [0:0] pin_q,
   output reg [0:0] line, output restart, output rx_bit, output reg rx_valid, output tx_stall);
   reg busy, started, rxh, txh;              // started: the start bit has passed
   wire fall = pin_q[0] & ~pin[0];           // an edge, so that a long break is one bad frame and not many
   wire sample = tag[0] ? rx_end & ~rxh : rx_mid;
   assign restart = ~busy & fall, rx_bit = pin_q[0], tx_stall = tag[0] & ~txh;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; busy <= 0; started <= 0; rxh <= 0; txh <= 0; rx_valid <= 0; end
      else begin
         line[0] <= ~tx_act | tx_bit;
         txh <= tx_act & (txh ^ tx_end);
         rxh <= busy & (rxh ^ rx_end);
         started <= busy & (started | sample);
         // a start bit that is high in its middle was a glitch
         busy <= busy ? ~(sample & (started ? rx_last : pin[0])) : fall;
         rx_valid <= sample & busy & started;
      end
endmodule
