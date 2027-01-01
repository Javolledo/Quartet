// PDI device, bit layer. pin 0 = PDI_DATA, pin 1 = PDI_CLK. line 0 = PDI_DATA, line 1 = drive it.
// Samples when PDI_CLK rises and changes the data when it falls. The transmitter waits for each falling edge.
// tag[0]: drive this word. tag[1]: as the real device, only the first of several equal bits: the bus keeper holds the
// rest, and if somebody else moves the line in that time, ev[0] is a collision.
// A start bit needs a high bit before it, so the end of a long BREAK is not a byte.
// Use DIV = 1. Enable TXEN, RXEN, FABEN. LSB first. RXNB: data, parity and two stop bits.
module fabric (
   input clk, input rst_n, input [1:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input rx_last,
   input [1:0] tag,
   output reg [1:0] line, output rx_bit, output rx_valid, output tx_stall, output reg [0:0] ev);
   reg last, busy, mine;
   wire rise = pin[1] & ~pin_q[1], fall = ~pin[1] & pin_q[1];
   wire next = ~tx_act | tx_bit;
   assign rx_bit = pin[0], rx_valid = rise & busy, tx_stall = ~fall;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 2'b01; last <= 0; busy <= 0; mine <= 0; ev <= 0; end
      else begin
         if (fall) begin
            line[0] <= next;
            line[1] <= tx_act & tag[0] & (~tag[1] | (next ^ line[0]));
            mine <= tx_act & tag[0];
         end
         if (rise) last <= pin[0];
         if (rise) busy <= busy ? ~rx_last : last & ~pin[0] & ~mine;
         ev[0] <= rise & mine & ~line[1] & (pin[0] ^ line[0]);
      end
endmodule
