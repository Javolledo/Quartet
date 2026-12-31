// The output sees D. The other element needs the previous value.
module fabric(input clk, rst_n, tx_bit, tx_end, output restart, rx_valid);
   reg old;
   assign restart = tx_bit ^ tx_end;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) old <= 0;
      else old <= restart;
   assign rx_valid = old & tx_end;
endmodule
