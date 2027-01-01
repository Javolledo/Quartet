// ----------------------------------------------------------------------------
// Module    : tt_um_javolledo_quartet
// Purpose   : pins of the Tiny Tapeout tile: reset and input synchronisers, and one instance of the core.
// Interface : fixed by Tiny Tapeout. The use of each pin is in docs/spec.md, sections 11 and 12.
// Latency   : inputs, two clocks.
// ----------------------------------------------------------------------------
module tt_um_javolledo_quartet #(
   parameter int unsigned N_CLUSTER = 1            // 1 or 2
) (
   input  logic [7:0] ui_in,
   output logic [7:0] uo_out,
   input  logic [7:0] uio_in,
   output logic [7:0] uio_out,
   output logic [7:0] uio_oe,
   input  logic       ena,
   input  logic       clk,
   input  logic       rst_n
);

   localparam int unsigned N_SYNC = 3 + quartet_pkg::N_IN;

   logic                             rst_sync_n;
   logic [N_SYNC-1:0]                pin_raw, pin_sync;
   logic                             host_miso, host_irq;
   logic [quartet_pkg::N_OUT-1:0]    level, enable;
   logic                             unused;

   assign pin_raw = {ui_in[7:3], uio_in, ui_in[2:0]};

   reset_sync u_reset_sync (
      .clk(clk),
      .rst_n(rst_n),
      .rst_n_o(rst_sync_n)
   );

   input_sync #(
      .W(N_SYNC)
   ) u_input_sync (
      .clk(clk),
      .pin_i(pin_raw),
      .level_o(pin_sync)
   );

   core #(
      .N_CLUSTER(N_CLUSTER)
   ) u_core (
      .clk(clk),
      .rst_n(rst_sync_n),
      .host_cs_n_i(pin_sync[0]),
      .host_sck_i(pin_sync[1]),
      .host_mosi_i(pin_sync[2]),
      .host_miso_o(host_miso),
      .host_irq_o(host_irq),
      .pin_i(pin_sync[N_SYNC-1:3]),
      .pin_level_o(level),
      .pin_enable_o(enable)
   );

   assign uio_out = level[7:0];
   assign uio_oe  = enable[7:0];
   assign uo_out  = {level[13:10], host_miso, host_irq, level[9:8]};
   assign unused  = &{ena, enable[quartet_pkg::N_OUT-1:8], 1'b0};

endmodule
