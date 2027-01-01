// LED strip for pulse_in.s, mode 2. pin 0 = the wire. A bit is its level MID + 1 to MID + 2 clocks after the edge that
// rises. After four times DIV clocks without such an edge the picture is over: EV0, and the last word ends there.
module fabric (input clk, input rst_n, input [0:0] pin, input [0:0] pin_q, input rx_mid, input rx_end, output restart,
               output rx_bit, output rx_valid, output rx_cut, output [0:0] ev);
   reg armed, over;
   reg [1:0] quiet;
   assign restart = pin[0] & ~pin_q[0], rx_bit = pin[0], rx_valid = armed & rx_mid, rx_cut = over, ev[0] = over;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin armed <= 0; over <= 0; quiet <= 0; end
      else if (restart) begin armed <= 1; over <= 0; quiet <= 0; end
      else begin
         if (rx_mid) armed <= 0;
         if (rx_end & ~over) begin quiet <= quiet + 1'b1; over <= &quiet; end
      end
endmodule
