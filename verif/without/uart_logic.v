// UART receiver in the eFPGA: 4 LUTs. Pin 0 = RX. It sees the start edge to one clock, and a thread to four.
// A word is the whole frame: start bit, data, stop bit. After the stop bit it looks for the next edge, so a long break is one bad frame.
// Until the edge `restart` holds the bit timer at 0, so MID is counted from one clock after it.
module fabric(input clk, rst_n, input [0:0] pin, pin_q, input rx_mid, rx_last, output rx_bit, rx_valid, restart);
   reg busy;
   wire fall = pin_q[0] & ~pin[0];
   assign rx_bit = pin[0], rx_valid = busy & rx_mid, restart = ~busy;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) busy <= 0;
      else busy <= busy ? ~(rx_mid & rx_last) : fall;
endmodule
