// LIN: UART 8N1 on one wire, with the break field and a check of the bits that we send. pin 0 = bus, line 0 = bus, 1 = recessive.
// ev[0]: a break, a low stop bit after eight zeros. ev[1]: the bus is not what we send, seen at the end of the bit.
// Set MID halfway through a bit, LSB first, eight data bits. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_act, input rx_mid, input [1:0] pin_q,
   output reg [0:0] line, output restart, output rx_bit, output reg rx_valid, output reg [1:0] ev);
   wire [3:0] n;  wire nine;  reg busy, ones;   // ones: some data bit was a one
   fabric_counter #(.LIMIT(9), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~busy), .q(n), .tc(nine));
   assign restart = ~busy & pin_q[0] & ~pin[0], rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; busy <= 0; ones <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= ~tx_act | tx_bit;
         busy <= busy ? ~(rx_mid & nine) : restart;
         ones <= busy & (ones | (rx_mid & pin_q[0]));
         rx_valid <= rx_mid & busy & ~nine & (n != 0);
         ev <= {tx_end & (line[0] ^ pin_q[0]), rx_mid & nine & busy & ~pin_q[0] & ~ones};
      end
endmodule
