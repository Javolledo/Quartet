// Only for timing: the path from the output of the program memory to the operand registers of the sequencer.
// The delay that tools/synth.sh prints for it comes on top of the access time of the memory.
module operands (
   input clk, rst_n, input [15:0] ir, input [1:0] thread, input we, input [4:0] wa, input [15:0] wd,
   output reg [15:0] xa, xb
);
   reg [15:0] rf [0:31];  integer i;
   wire [2:0] rb = (ir[15:12] == 4'h6) ? 3'd6 : (ir[15:12] == 4'h7) ? 3'd7 : ir[8:6];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin for (i = 0; i < 32; i = i + 1) rf[i] <= 0; xa <= 0; xb <= 0; end
      else begin
         if (we) rf[wa] <= wd;
         xa <= rf[{thread, ir[11:9]}]; xb <= rf[{thread, rb}];
      end
endmodule
