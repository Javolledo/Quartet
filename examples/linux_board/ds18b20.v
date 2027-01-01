// 1-Wire DS18B20 target, bit layer (extends sw/fabric/onewire_target.v with presence mode).
// Pin 0 reads the bus; line 0 drives open drain (1 releases). LSB first, DIV = 48 us, MID = 30 us.
// tag[0] = 0 (TXSYNC=1): bit slot starts at falling edge; 0 held low until rx_mid; sampled at rx_mid.
//   ev[0] rises when the bus stays low for 8 DIV periods (384 us), detecting a reset pulse.
// tag[0] = 1 (TXSYNC=0): direct transmit for the presence pulse (line 0 = ~tx_act | tx_bit).
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_mid, input rx_end,
   input [0:0] tag, input [1:0] pin_q,
   output reg [0:0] line, output tx_stall, restart, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   reg armed;
   wire reset_det;
   fabric_counter #(.LIMIT(8), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(pin[0]), .q(), .tc(reset_det));
   assign restart = pin_q[0] & ~pin[0] & ~armed & ~tag[0];
   assign tx_stall = ~tag[0] & ~armed;
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; armed <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         armed <= restart | (armed & ~rx_end);
         line[0] <= tag[0] ? (~tx_act | tx_bit) : (restart ? (~tx_act | tx_bit) : (line[0] | rx_mid));
         rx_valid <= rx_mid & armed;
         ev[0] <= reset_det;
      end
endmodule
