// Named counter for limits, saturation and conditional clear.
`ifdef MAPPING
(* blackbox *)
`endif
module fabric_counter #(parameter LIMIT=15, SAT=0, CLR_EN=0)
   (input clk, rst_n, en, clr, output reg [3:0] q, output tc);
   assign tc = q == LIMIT;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) q <= 0;
      else if (clr && (en || !CLR_EN)) q <= 0;
      else if (en && !tc) q <= q + 1'b1;
      else if (en && !SAT) q <= 0;
endmodule
