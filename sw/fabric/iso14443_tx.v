// Modified Miller of a contactless card reader (ISO 14443 type A). line 0: 1 = field on. The timer gives a quarter of a bit.
// A one has a pause after half a bit. A zero has a pause at its start, except after a one.
// Set DIV to a quarter bit, LSB first. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act,
   output reg [0:0] line, output tx_stall);
   wire [3:0] ph;  wire q4;  reg one;           // one: the previous bit was a one
   fabric_counter #(.LIMIT(3)) u_ph (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(ph), .tc(q4));
   assign tx_stall = ~q4;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; one <= 0; end
      else begin
         line[0] <= ~(tx_act & (tx_bit ? ph[1:0] == 2'd2 : ph[1:0] == 2'd0 & ~one));
         one <= tx_act & ((tx_end & q4) ? tx_bit : one);
      end
endmodule
