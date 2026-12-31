// BiSS-C controller: line 0 = MA clock, idle high. pin 0 = SLO data. The encoder answers with zeros, a one, and then the data.
// Only the bits after that one are stored. ev[0]: the answer begins, so the thread can count the bits.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output rx_bit, output reg rx_valid, output reg [0:0] ev);
   `PIN_Q
   reg ack, go;
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; ack <= 0; go <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= ~tx_act | ~tx_half;
         ack <= tx_act & (ack | (tx_end & ~pin[0]));
         go  <= tx_act & (go | (ack & tx_end & pin[0]));
         rx_valid <= tx_end & go;
         ev[0] <= ack & ~go & tx_end & pin[0];
      end
endmodule
