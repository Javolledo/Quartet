// Seventeen independent inputs exceed even four first-level LUTs.
module fabric(input clk, rst_n, input [3:0] pin, tag, input tx_bit, tx_act,
              tx_half, tx_end, rx_end, rx_mid, crc_msb, rx_hunt, rx_last, output reg rx_cut);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) rx_cut <= 0;
      else rx_cut <= ^{pin, tag, tx_bit, tx_act, tx_half, tx_end, rx_end, rx_mid, crc_msb, rx_hunt, rx_last};
endmodule
