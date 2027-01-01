// Models of the Xilinx primitives that top.sv instantiates, for simulation only. Synthesis never reads this file.
`timescale 1ns/1ps

module IBUFDS (input wire I, input wire IB, output wire O);
   assign O = (I === !IB) ? I : 1'bx;
endmodule

module BUFG (input wire I, output wire O);
   assign O = I;
endmodule

module IOBUF (inout wire IO, input wire I, input wire T, output wire O);
   assign IO = T ? 1'bz : I;
   assign O  = IO;
endmodule

module MMCME2_BASE #(
   parameter real    CLKIN1_PERIOD    = 0.0,
   parameter real    CLKFBOUT_MULT_F  = 5.0,
   parameter integer DIVCLK_DIVIDE    = 1,
   parameter real    CLKOUT0_DIVIDE_F = 1.0
) (
   input  wire CLKIN1, CLKFBIN, PWRDWN, RST,
   output wire CLKFBOUT, CLKFBOUTB, CLKOUT0B, CLKOUT1, CLKOUT1B, CLKOUT2, CLKOUT2B, CLKOUT3, CLKOUT3B, CLKOUT4,
   output wire CLKOUT5, CLKOUT6,
   output reg  CLKOUT0,
   output reg  LOCKED
);
   real half;
   assign CLKFBOUT = 1'b0;
   initial begin
      CLKOUT0 = 1'b0;
      LOCKED  = 1'b0;
      half    = CLKIN1_PERIOD * DIVCLK_DIVIDE * CLKOUT0_DIVIDE_F / CLKFBOUT_MULT_F / 2.0;
      fork
         forever #(half) CLKOUT0 = !CLKOUT0;
         #200 LOCKED = 1'b1;
      join
   end
endmodule

// The TAP is in tb.sv; the two BSCANE2 look at it, as the primitive looks at the TAP of the device.
module BSCANE2 #(
   parameter integer JTAG_CHAIN = 1
) (
   input  wire TDO,
   output wire CAPTURE, DRCK, RESET, RUNTEST, SEL, SHIFT, TCK, TDI, TMS, UPDATE
);
   assign TCK     = tb.tck;
   assign TMS     = tb.tms;
   assign TDI     = tb.tdi;
   assign SEL     = tb.ir == (JTAG_CHAIN == 1 ? 6'h02 : 6'h03) && tb.state != 4'd0;
   assign RESET   = tb.state == 4'd0;
   assign RUNTEST = tb.state == 4'd1;
   assign CAPTURE = tb.state == 4'd3;
   assign SHIFT   = tb.state == 4'd4;
   assign UPDATE  = tb.state == 4'd8;
   assign DRCK    = SEL && (CAPTURE || SHIFT) && TCK;
endmodule
