// I2S receiver in the eFPGA: 5 LUTs. Pin 0 = SCK, pin 1 = WS, pin 2 = SD.
// It takes WS and SD as they were one clock before it saw SCK rise, so they may change with that edge. WS changes one bit before the
// end of a half: that bit ends the word, and so every half starts a new one. EV0: a left half begins.
module fabric(input clk, rst_n, input [2:0] pin, input [1:0] pin_q, output rx_bit, rx_valid, rx_cut, output [0:0] ev);
   reg sd, ws;
   wire rise = pin[0] & ~pin_q[0];
   assign rx_bit = sd, rx_valid = rise, rx_cut = rise & (pin_q[1] ^ ws), ev[0] = ~ws;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin sd <= 0; ws <= 1; end
      else begin
         sd <= pin[2];
         if (rise) ws <= pin_q[1];
      end
endmodule
