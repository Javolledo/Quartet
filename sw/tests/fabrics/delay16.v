// One full word of delay, one bit per clock.
module fabric(input clk, rst_n, tx_bit, output rx_bit);
   reg [15:0] history;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) history <= 0;
      else history <= {history[14:0], tx_bit};
   assign rx_bit = history[15];
endmodule
