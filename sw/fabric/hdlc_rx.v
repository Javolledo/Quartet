// HDLC receiver: clock recovery, removal of inserted zeros, flags (ev[0], and the next word starts there) and aborts (ev[1]).
// Pin 0 data. Sample halfway through a bit. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_mid, input [1:0] pin_q,
   output restart, output rx_bit, output reg rx_valid, output rx_cut, output reg [1:0] ev);
   wire [3:0] n;  wire six;                     // ones in a row: 5 and a zero = inserted, 6 and a zero = flag, 7 = abort
   assign restart = pin_q[0] ^ pin[0], rx_cut = ev[0], rx_bit = pin_q[0];
   fabric_counter #(.LIMIT(6), .SAT(1), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~pin[0]), .q(n), .tc(six));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin rx_valid <= 0; ev <= 0; end
      else begin
         rx_valid <= rx_mid & ~(n[2] & n[0] & ~pin[0]);
         ev <= {rx_mid & six & pin[0], rx_mid & six & ~pin[0]};
      end
endmodule
