// ----------------------------------------------------------------------------
// Module    : jtag_spi
// Purpose   : SPI master of the host port of the chip, fed by USER1: one DR scan is one command (spec, section 12).
// Interface : the select goes low at Capture-DR and high at Update-DR. Every shifted bit gives one SPI clock, with
//             the bit of TDI on MOSI. The chip's MISO goes straight to TDO, so the bit read in a shift cycle is
//             the one that the SPI clock of that cycle takes. The bytes are therefore sent most significant bit
//             first.
// Latency   : SPI clock one clock after rise_i, high for SCK_HIGH clocks.
// ----------------------------------------------------------------------------
module jtag_spi (
   input  logic clk,
   input  logic rst_n,
   input  logic sel_i,
   input  logic capture_i,
   input  logic update_i,
   input  logic shift_i,
   input  logic rise_i,
   input  logic bit_i,
   output logic cs_n_o,
   output logic sck_o,
   output logic mosi_o
);

   localparam logic [2:0] SCK_HIGH = 3'd4;         // the chip needs 3 at least

   logic       active_q, active_next;
   logic [2:0] cnt_clk_q, cnt_clk_next;            // 0: no SPI clock pending
   logic       sck_q, sck_next;
   logic       mosi_q, mosi_next;

   always_comb begin : p_next
      active_next  = active_q;
      cnt_clk_next = cnt_clk_q;
      mosi_next    = mosi_q;
      sck_next     = (cnt_clk_q != '0) && (cnt_clk_q <= SCK_HIGH);
      if ((cnt_clk_q != '0) && (cnt_clk_q <= SCK_HIGH)) begin
         cnt_clk_next = cnt_clk_q + 3'd1;
      end else begin
         cnt_clk_next = '0;
      end
      if (active_q && shift_i && rise_i) begin
         cnt_clk_next = 3'd1;
         mosi_next    = bit_i;
      end
      if (sel_i && capture_i) begin
         active_next = 1'b1;
      end
      if (!sel_i || update_i) begin
         active_next = 1'b0;
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         active_q  <= 1'b0;
         cnt_clk_q <= '0;
         sck_q     <= 1'b0;
         mosi_q    <= 1'b0;
      end else begin
         active_q  <= active_next;
         cnt_clk_q <= cnt_clk_next;
         sck_q     <= sck_next;
         mosi_q    <= mosi_next;
      end
   end

   assign cs_n_o = !active_q;
   assign sck_o  = sck_q;
   assign mosi_o = mosi_q;

endmodule
