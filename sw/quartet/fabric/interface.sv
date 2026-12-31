// Port types in the bit order of section 10.
package quartet_pkg;
  typedef struct packed {
    logic [3:0] tag;
    logic rx_last, rx_hunt, crc_msb, rx_end, rx_mid;
    logic tx_act, tx_half, tx_end, tx_bit;
    logic [3:0] pin;
  } fab_in_t;
  typedef logic [12:0] fab_out_t;
endpackage
(* blackbox *)
module cfg_word #(parameter W = 16)
  (input clk, rst_n, we_i, input [W-1:0] data_i, output [W-1:0] word_o);
endmodule
