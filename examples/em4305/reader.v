// EM4305 reader: the field. One bit of a word is one period of the field, and the bits follow the receive bit timer
// (TXSYNC), which never stops. So the field goes on by itself between two words, and a gap is made of whole periods.
// Enable FABEN, TXEN, TXSYNC. DIV = clocks of one period, MID = half of it.
module fabric (input tx_bit, input tx_half, input tx_act, input [3:0] tag, output [1:0] line);
   wire field = tag[0] & (tx_bit | ~tx_act);    // tag[0]: field on. A 0 that is being sent is a field stop
   assign line[0] = field & tx_half;            // to the coil driver, low without field
   assign line[1] = ~field;                     // MOD of a front end with its own oscillator: high stops the field
endmodule
