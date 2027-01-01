// ----------------------------------------------------------------------------
// Module    : clock_gen
// Purpose   : the clock of the whole design, 1200 MHz / OUT_DIV, from the 200 MHz oscillator of the card.
// Interface : clk200_p_i, clk200_n_i are the balls J19 and H19. locked_o is high while clk_o is good.
// Latency   : none.
// ----------------------------------------------------------------------------
module clock_gen #(
   parameter int unsigned OUT_DIV = 40             // 40: 30 MHz
) (
   input  logic clk200_p_i,
   input  logic clk200_n_i,
   output logic clk_o,
   output logic locked_o
);

   localparam real IN_NS    = 5.0;
   localparam real VCO_MULT = 6.0;                 // 1200 MHz, inside the 600-1440 MHz of speed grade -2 and -3

   logic clk200, clk_raw, fb;

   IBUFDS u_ibufds (
      .I(clk200_p_i),
      .IB(clk200_n_i),
      .O(clk200)
   );

   // The feedback stays inside the MMCM: the phase against the oscillator does not matter.
   MMCME2_BASE #(
      .CLKIN1_PERIOD(IN_NS),
      .CLKFBOUT_MULT_F(VCO_MULT),
      .DIVCLK_DIVIDE(1),
      .CLKOUT0_DIVIDE_F(OUT_DIV)
   ) u_mmcm (
      .CLKIN1(clk200),
      .CLKFBIN(fb),
      .CLKFBOUT(fb),
      .CLKOUT0(clk_raw),
      .LOCKED(locked_o),
      .PWRDWN(1'b0),
      .RST(1'b0),
      .CLKFBOUTB(),
      .CLKOUT0B(),
      .CLKOUT1(),
      .CLKOUT1B(),
      .CLKOUT2(),
      .CLKOUT2B(),
      .CLKOUT3(),
      .CLKOUT3B(),
      .CLKOUT4(),
      .CLKOUT5(),
      .CLKOUT6()
   );

   BUFG u_bufg (
      .I(clk_raw),
      .O(clk_o)
   );

endmodule
