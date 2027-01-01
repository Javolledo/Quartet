// ----------------------------------------------------------------------------
// Module    : pin_meter
// Purpose   : counts the rising edges of one uo pin and notes the time of the last one, to measure a period.
// Interface : time_o counts clocks since reset. stamp_o is time_o at the last rising edge.
// Latency   : one clock.
// ----------------------------------------------------------------------------
module pin_meter (
   input  logic                         clk,
   input  logic                         rst_n,
   input  logic [2:0]                   sel_i,
   input  logic [acorn_pkg::N_UO-1:0]   uo_i,
   output logic [acorn_pkg::EDGE_W-1:0] edges_o,
   output logic [acorn_pkg::TIME_W-1:0] stamp_o,
   output logic [acorn_pkg::TIME_W-1:0] time_o
);

   logic                         level, level_q, rise;
   logic [acorn_pkg::EDGE_W-1:0] cnt_edge_q, cnt_edge_next;
   logic [acorn_pkg::TIME_W-1:0] cnt_time_q, cnt_time_next, stamp_q, stamp_next;

   assign level         = uo_i[sel_i];
   assign rise          = level && !level_q;
   assign cnt_time_next = cnt_time_q + acorn_pkg::TIME_W'(1);
   assign cnt_edge_next = cnt_edge_q + {{(acorn_pkg::EDGE_W-1){1'b0}}, rise};
   assign stamp_next    = rise ? cnt_time_q : stamp_q;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         level_q    <= 1'b0;
         cnt_edge_q <= '0;
         cnt_time_q <= '0;
         stamp_q    <= '0;
      end else begin
         level_q    <= level;
         cnt_edge_q <= cnt_edge_next;
         cnt_time_q <= cnt_time_next;
         stamp_q    <= stamp_next;
      end
   end

   assign edges_o = cnt_edge_q;
   assign stamp_o = stamp_q;
   assign time_o  = cnt_time_q;

endmodule
