// ----------------------------------------------------------------------------
// Module    : reset_sync
// Purpose   : reset that asserts at once and releases in step with the clock.
// Interface : rst_n is the pin. rst_n_o goes to every other module.
// Latency   : released two clocks after the pin.
// ----------------------------------------------------------------------------
module reset_sync (
   input  logic clk,
   input  logic rst_n,
   output logic rst_n_o
);

   logic settle_q, release_q;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         settle_q  <= 1'b0;
         release_q <= 1'b0;
      end else begin
         settle_q  <= 1'b1;
         release_q <= settle_q;
      end
   end

   assign rst_n_o = release_q;

endmodule
