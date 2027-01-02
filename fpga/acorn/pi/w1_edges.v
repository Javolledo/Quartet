// Every edge of one wire, for w1_edges.s. Pin 0 is the wire. EV0 rises two clocks after the edge has come to the input, whatever its direction, and
// CAP keeps that time. Edges in clocks that follow one another are one event. It drives nothing.
module fabric (input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, output reg [0:0] ev);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) ev <= 0;
      else        ev <= pin[0] ^ pin_q[0];
endmodule
