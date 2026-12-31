// Named counter for limits, saturation and conditional clear.
`ifdef MAPPING
(* blackbox *)
`endif
module fabric_counter #(parameter LIMIT=15, SAT=0, CLR_EN=0)
   (input clk, rst_n, en, clr, output [3:0] q, output tc);
   // Reset and the terminal test keep the count in [0, LIMIT].
   localparam WIDTH = LIMIT < 2 ? 1 : $clog2(LIMIT + 1);
   reg [WIDTH-1:0] value;
   assign q = value;
   assign tc = q == LIMIT;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) value <= 0;
      else if (clr && (en || !CLR_EN)) value <= 0;
      else if (en && !tc) value <= value + 1'b1;
      else if (en && !SAT) value <= 0;
endmodule
