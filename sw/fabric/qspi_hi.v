// The other half of qspi_lo.v. pin 0 = clock of that unit. line 0, 1 = the two high data lines, which change at the falling edge.
// DIV = 1. After the falling edge it takes two bits, one per clock of the chip.
// Send MSB first. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input [1:0] pin_q,
   output reg [1:0] line, output tx_stall);
   reg second, b;
   wire fall = pin_q[0] & ~pin[0];
   assign tx_stall = ~(fall | second);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; second <= 0; b <= 0; end
      else begin
         second <= fall;
         if (fall) b <= tx_bit;
         if (second) line <= {b, tx_bit};
      end
endmodule
