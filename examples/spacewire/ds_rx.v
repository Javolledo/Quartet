// Data-strobe receiver, 6 clocks per bit at 10 Mbit/s. Pin 0 is data and 1 is strobe. One changes at each bit.
// A word holds 4 bits for a control or 10 for data. ESC extends it to 8 bits for a NULL or 14 for a time code.
// ev[0]: silence for DIV clocks. ev[1]: parity error, until the eFPGA is switched off.
module fabric (
   input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input rx_end,
   output rx_bit, rx_valid, rx_cut, restart, output [1:0] ev);
   reg valid, ctl, prev, par, err, quiet, armed, ready, older, cut, finish;
   wire [3:0] n;
   wire last;
   wire bit_d = pin_q[0];
   wire flag  = n[0] & ~n[1] & ~n[2] & ~n[3];                  // bit 1 of the character
   wire cend  = ctl & n[0] & n[1];                             // bit 3 of a control character
   fabric_counter #(.LIMIT(9), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(valid), .clr(cend), .q(n), .tc(last));
   always @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin
         valid <= 0;
         ctl <= 0;
         prev <= 0;
         par <= 0;
         err <= 0;
         quiet <= 0;
         armed <= 0;
         ready <= 0;
         older <= 0;
         cut <= 0;
         finish <= 0;
      end else begin
         valid <= pin[0] ^ pin[1] ^ pin_q[0] ^ pin_q[1];
         if (valid) begin
            // The following parity and flag protect the last payload. Delay the shifter by two edges.
            older <= prev;
            prev <= bit_d;
            armed <= 1;
            ready <= armed;
            cut <= last | cend & ~(prev & bit_d);
            finish <= cut;
            if (flag) begin
               ctl <= bit_d;
            end
            par <= ~flag & (par ^ bit_d);
            err <= err | flag & ~(par ^ bit_d);
         end
         quiet <= quiet | (armed & ~valid & rx_end);
      end
   end
   assign rx_bit = older;
   assign rx_valid = valid & ready & ~err & ~quiet;
   assign restart = valid;
   assign rx_cut = rx_valid & finish & (par ^ bit_d);
   assign ev = {err, quiet};
endmodule
