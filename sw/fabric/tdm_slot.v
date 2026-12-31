// TDM bus with eight slots of 16 bits and an external clock: sends and receives only in slot tag[2:0].
// pin 0 = bit clock, 1 = data in, 2 = frame sync, high in the bit before the first slot. line 0 = data out, 1 = drive.
// Set DIV 1, MSB first, 16 bits per word. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input [3:0] tag, input [1:0] pin_q,
   output reg [1:0] line, output rx_bit, output reg rx_valid, output tx_stall);
   wire rise = pin[0] & ~pin_q[0], fall = ~pin[0] & pin_q[0];
   reg sync;  wire last;  wire [3:0] slot;      // the counters move at the falling edge, and sync holds the frame sync until then
   fabric_counter #(.LIMIT(15)) u_bit (.clk(clk), .rst_n(rst_n), .en(fall), .clr(fall & sync), .q(), .tc(last));
   reg [2:0] index;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) index <= 0;
      else if (fall & sync) index <= 0;
      else if (fall & last) index <= index + 1'b1;
   assign slot = {1'b0, index};
   wire mine = (slot[2:0] == tag[2:0]);
   assign rx_bit = pin_q[1], tx_stall = ~(rise & mine);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; sync <= 0; rx_valid <= 0; end
      else begin
         if (rise) sync <= pin[2];
         line <= {mine, tx_bit};
         rx_valid <= rise & mine;
      end
endmodule
