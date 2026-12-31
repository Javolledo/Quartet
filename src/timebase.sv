// ----------------------------------------------------------------------------
// Module    : timebase
// Purpose   : counts the clocks since reset. Its two low bits say which thread executes.
// Interface : time_o is TIME. high_late_o is the high half that TIME had four clocks ago, for the instruction nowh.
// Latency   : time_o is 0 in the first clock after reset.
// ----------------------------------------------------------------------------
module timebase (
   input  logic                          clk,
   input  logic                          rst_n,
   output logic [quartet_pkg::TIME_W-1:0] time_o,
   output logic [15:0]                   high_late_o
);

   localparam logic [15:0] LAST_OLD = 16'd3;       // TIME[15:0] of the last clock that still needs the old high half

   logic [quartet_pkg::TIME_W-1:0] time_q;
   logic [15:0]                    high_late_q;

   // The high half only changes when the low one starts again, so one copy, renewed four clocks later, is enough.
   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         time_q      <= '0;
         high_late_q <= '0;
      end else begin
         time_q <= time_q + quartet_pkg::TIME_W'(1);
         if (time_q[15:0] == LAST_OLD) begin
            high_late_q <= time_q[31:16];
         end
      end
   end

   assign time_o      = time_q;
   assign high_late_o = high_late_q;

endmodule
