// Every output, including both direct and inverted paths.
module fabric(input [3:0] pin, input [1:0] pin_q, input [3:0] tag,
              input rx_end, tx_act, rx_last, rx_hunt, crc_msb, tx_bit,
              output [3:0] line, output [1:0] ev, output rx_bit, rx_valid,
              tx_stall, restart, crc_bit, crc_valid, rx_cut);
   assign line = ~pin, ev = tag[1:0], rx_bit = pin_q[1], rx_valid = rx_end;
   assign tx_stall = tx_act & tag[3], restart = rx_hunt, rx_cut = rx_last;
   assign crc_bit = crc_msb ^ tx_bit, crc_valid = tag[2];
endmodule
