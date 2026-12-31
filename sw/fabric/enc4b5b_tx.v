// 4B5B transmitter (FDDI, 100BASE-X, USB-PD): four bits become five, MSB first. The transmit timer gives the bits of the line.
// Line 0 data. Send groups of four bits with no gap. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act,
   output [0:0] line, output tx_stall);
   wire [3:0] n;  wire fifth;  reg [2:0] sh;  reg [4:0] out, code;
   fabric_counter #(.LIMIT(4)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(n), .tc(fifth));
   assign tx_stall = fifth, line[0] = out[4];
   always @* case ({sh, tx_bit})
      4'h0: code = 5'b11110;  4'h1: code = 5'b01001;  4'h2: code = 5'b10100;  4'h3: code = 5'b10101;
      4'h4: code = 5'b01010;  4'h5: code = 5'b01011;  4'h6: code = 5'b01110;  4'h7: code = 5'b01111;
      4'h8: code = 5'b10010;  4'h9: code = 5'b10011;  4'hA: code = 5'b10110;  4'hB: code = 5'b10111;
      4'hC: code = 5'b11010;  4'hD: code = 5'b11011;  4'hE: code = 5'b11100;  default: code = 5'b11101;
   endcase
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin sh <= 0; out <= 0; end
      else if (tx_end) begin
         if (~fifth) sh <= {sh[1:0], tx_bit};
         out <= (n[1] & n[0]) ? code : {out[3:0], 1'b0};
      end
endmodule
