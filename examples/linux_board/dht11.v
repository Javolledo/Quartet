// DHT11 single-wire transmitter, line code. Line 0 drives open drain (1 releases).
// MSB first, DIV = 540 clocks (9.0 us at 60 MHz). Enable FABEN, TXEN, MSB.
// tag[0] = 0: raw 9 us units (preamble: 27 us high, 81 us low, 81 us high; trailer: 54 us low).
// tag[0] = 1: DHT11 bit encoding: 6 units (54 us) low, then 3 units (27 us) high for 0 or 8 units (72 us) high for 1.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act, input [0:0] tag,
   output reg [0:0] line, output tx_stall);
   wire [3:0] q;
   wire tc;
   wire en = tx_end & tag[0];
   wire clr = ~tag[0] | (tx_end & q[3] & ~tx_bit);
   fabric_counter #(.LIMIT(13)) u_n (.clk(clk), .rst_n(rst_n), .en(en), .clr(clr), .q(q), .tc(tc));
   wire bit_done = tc | (q[3] & ~tx_bit);
   wire is_high = q[3] | (q[2] & q[1]);
   assign tx_stall = tag[0] & ~bit_done;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 1;
      else line[0] <= ~tx_act | (tag[0] ? is_high : tx_bit);
endmodule
