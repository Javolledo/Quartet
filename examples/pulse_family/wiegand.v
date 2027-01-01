// Wiegand for pulse_in.s: line 3 rises when one of the two data wires goes low. pin 0 = D0, pin 1 = D1.
module fabric (input [1:0] pin, output [3:0] line);
   assign line = {~(pin[0] & pin[1]), 3'b000};
endmodule
