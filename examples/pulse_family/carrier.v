// Carrier of an infrared LED: while pin 0, the output of pulse_out.s, is high, line 0 is high from rx_end to rx_mid.
module fabric (input clk, input rst_n, input [0:0] pin, input rx_mid, input rx_end, output reg [0:0] line);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 0;
      else line[0] <= pin[0] & (rx_end | line[0] & ~rx_mid);
endmodule
