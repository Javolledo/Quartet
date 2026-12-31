// Feasibility model: CRC of any width up to 32. Polynomial and seed are left-aligned, so no width register is needed.
module crc (
   input clk, rst_n, input we, a, input [31:0] d, input init, v, b,
   output reg [31:0] c,
   output     [31:0] rev_n                      // bit-reversed and inverted, ready to send LSB first
);
   reg [31:0] poly, seed;
   genvar i;
   generate for (i = 0; i < 32; i = i + 1) begin : g assign rev_n[i] = ~c[31-i]; end endgenerate
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin poly <= 0; seed <= 0; c <= 0; end
      else begin
         if (we && a)  seed <= d;
         if (we && !a) poly <= d;
         if (init)     c <= seed;
         else if (v)   c <= {c[30:0], 1'b0} ^ ((c[31] ^ b) ? poly : 32'd0);
      end
endmodule
