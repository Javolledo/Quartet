// The eFPGA as wires: no gate of two inputs and no flip-flop. Every bit that the unit sends goes to its CRC, and nowhere else.
// Pin 0 = CAN bus: EV0 is its falling edge.
module fabric(input [0:0] pin, input tx_bit, tx_end, output crc_bit, crc_valid, output [0:0] ev);
   assign crc_bit = tx_bit, crc_valid = tx_end, ev = ~pin;
endmodule
