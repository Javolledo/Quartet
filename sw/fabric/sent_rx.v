// SENT (SAE J2716): each nibble is the time between two falling edges, 12 to 27 ticks. The receive timer gives the tick.
// The count modulo 16 plus 4 is the nibble. It goes to the thread as four bits, MSB first. ev[0]: calibration pulse, more than 32 ticks.
// Pin 0 input. Receive four bits at a time. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_end, input [1:0] pin_q,
   output restart, output rx_bit, rx_valid, output reg [0:0] ev);
   wire [3:0] q;  wire last;  reg [1:0] laps;  reg [4:0] sh;   // sh: the nibble and a one that marks its end
   assign restart = pin_q[0] & ~pin[0];
   fabric_counter #(.LIMIT(15)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(restart), .q(q), .tc(last));
   assign rx_bit = sh[4], rx_valid = |sh[3:0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin laps <= 0; sh <= 0; ev <= 0; end
      else begin
         if (restart)         laps <= 0;
         else if (rx_end & last) laps <= {laps[1] | laps[0], 1'b1};
         sh <= (restart & ~laps[1]) ? {q[3] ^ q[2], ~q[2], q[1:0], 1'b1} : {sh[3:0], 1'b0};
         ev[0] <= restart & laps[1];
      end
endmodule
