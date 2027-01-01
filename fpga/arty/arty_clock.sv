// ----------------------------------------------------------------------------
// Module    : arty_clock
// Purpose   : the clock of the whole design, 25 MHz, from the 100 MHz oscillator of the board. X1 of the PHY has it too.
// Interface : clk100_i is ball E3. locked_o is high while clk_o is good.
// Latency   : none.
// ----------------------------------------------------------------------------
module arty_clock (
   input  logic clk100_i,
   output logic clk_o,
   output logic locked_o
);

   localparam real IN_NS    = 10.0;
   localparam real VCO_MULT = 10.0;                // 1000 MHz, inside the 600-1200 MHz of speed grade -1
   localparam real OUT_DIV  = 40.0;                // 25 MHz

   logic clk100, clk_raw, fb;

   IBUF u_ibuf (
      .I(clk100_i),
      .O(clk100)
   );

   // The feedback stays inside the MMCM: the phase against the oscillator does not matter.
   MMCME2_BASE #(
      .CLKIN1_PERIOD(IN_NS),
      .CLKFBOUT_MULT_F(VCO_MULT),
      .DIVCLK_DIVIDE(1),
      .CLKOUT0_DIVIDE_F(OUT_DIV)
   ) u_mmcm (
      .CLKIN1(clk100),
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
