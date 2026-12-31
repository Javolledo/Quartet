// Bluetooth LE whitening, x^7 + x^4 + 1, in the direction that tag[0] says: 0 = the bits sent, 1 = the bits received with rx_mid.
// While tag[1] = 1 the register waits at its start: position 0 is a one, and the rest is channel 0. Seven flip-flops in a chain: a function limited by flip-flops, not by logic.
// Pin 0 input, line 0 output. Use one bit per period and sample halfway. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid, input [3:0] tag, input [1:0] pin_q,
   output reg [0:0] line, output restart, output reg rx_bit, rx_valid);
   reg [6:0] w;
   wire step = tag[0] ? rx_mid : tx_end;
   assign restart = pin_q[0] ^ pin[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin w <= 0; line <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         if (tag[1])   w <= 7'b0000001;
         else if (step) w <= {w[5:4], w[3] ^ w[6], w[2:0], w[6]};
         line[0] <= tx_act & (tx_bit ^ w[6]);
         rx_bit <= pin_q[0] ^ w[6];
         rx_valid <= rx_mid & ~tag[1];
      end
endmodule
