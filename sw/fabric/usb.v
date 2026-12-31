// USB low speed, one unit for both directions: D+ and D- with stuffing, NRZI, end of packet, clock recovery and unstuffing.
// pin 0 = D+, 1 = D-. line 0 = D+, 1 = D-, 2 = drive. tag[0] = 1: this word is the end of packet (SE0), and it holds zeros.
// The two directions never work at the same time, so they share the counter of ones.
// One bit per period, MID halfway, LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid, input [3:0] tag, input [1:0] pin_q,
   output reg [2:0] line, output tx_stall, restart, output reg rx_bit, rx_valid, output reg [0:0] ev);
   reg p, j;  wire six;                      // j: level of the previous bit, 1 = J, which is D- high at low speed
   assign restart = pin_q[1] ^ pin[1];
   wire b = (pin_q[1] == p);
   wire next = tag[0] | (j ^ (~tx_bit | six));  // level of the bit being sent. After the end of packet comes J
   assign tx_stall = six & tx_act;
   fabric_counter #(.LIMIT(6), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_act ? tx_end : rx_mid),
      .clr(tx_act ? ~tx_bit : ~b), .q(), .tc(six));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin p <= 0; j <= 1; line <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         j <= ~tx_act | (tx_end ? next : j);
         line <= {tx_act, next & ~tag[0], ~next};
         rx_valid <= rx_mid & ~six & ~tx_act;
         if (rx_mid) begin p <= pin_q[1]; rx_bit <= b; end
         ev[0] <= ~pin[0] & ~pin[1];            // both lines low: end of packet or bus reset
      end
endmodule
