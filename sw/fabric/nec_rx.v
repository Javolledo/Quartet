// NEC infrared receiver: the time between two falling edges is the bit, 4 or 8 units of 281 us. The receive timer gives the unit.
// 48 units are the start of a frame, ev[0], as any longer pause, and 40 are a repeated key, ev[1]. pin 0 = detector, active low.
// Use DIV for one tick. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_end, input [1:0] pin_q,
   output restart, output reg rx_bit, rx_valid, output reg [1:0] ev);
   wire [3:0] n;  wire end16;  reg [1:0] laps;  // laps: 0, 1, 2 or more turns of the counter
   assign restart = pin_q[0] & ~pin[0];
   fabric_counter #(.LIMIT(15)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(restart), .q(n), .tc(end16));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin laps <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         if (restart) laps <= 0; else if (rx_end & end16) laps <= {laps[1] | laps[0], ~laps[0] | laps[1]};
         rx_bit <= n[3] | (n[2] & n[1]);        // 6 or more
         rx_valid <= restart & (laps == 0);
         ev <= {restart & (laps == 2) & (n[3] ^ n[2]), restart & (laps == 3 | (laps == 2 & n[3] & n[2]))};
      end
endmodule
