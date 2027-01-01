// The eFPGA as wires: no gate and no flip-flop. Every bit that the unit sends goes to its CRC, and nowhere else.
module fabric(input tx_bit, tx_end, output crc_bit, crc_valid);
   assign crc_bit = tx_bit, crc_valid = tx_end;
endmodule
