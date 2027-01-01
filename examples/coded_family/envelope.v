// The envelope of a reader's field: line 3 is high while pin 0 has had an edge in the last 12 periods of the receive
// timer. With DIV = 1 us that is the gap detector of a 125 kHz tag. Enable FABEN.
module fabric (input clk, input rst_n, input [0:0] pin, input [0:0] pin_q, input rx_end, output reg [3:0] line);
   wire quiet;
   fabric_counter #(.LIMIT(12), .SAT(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(pin[0] ^ pin_q[0]), .q(),
      .tc(quiet));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 0;
      else line <= {~quiet, 3'b000};
endmodule
