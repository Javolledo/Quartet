// ----------------------------------------------------------------------------
// Module    : acorn_pkg
// Purpose   : layout of the control and status register that JTAG reaches through USER2. acorn.py mirrors it.
// Interface : all positions count from the first bit that is shifted.
// Latency   : none.
// ----------------------------------------------------------------------------
package acorn_pkg;

   localparam int unsigned N_WIRE   = 4;           // Pi wires: 0 J2, 1 K2, 2 J5, 3 H5
   localparam int unsigned SEL_W    = 5;           // pin behind a wire: 0-7 uio, 8-12 ui3-ui7, 13-18 uo0 1 4 5 6 7
   localparam int unsigned SEL_UI   = 8;
   localparam int unsigned SEL_UO   = 13;
   localparam int unsigned N_UIO    = 8;
   localparam int unsigned N_UI     = 5;           // ui3-ui7: ui0-ui2 are the host port, which JTAG drives
   localparam int unsigned N_UO     = 8;

   localparam int unsigned REG_W    = 168;
   localparam int unsigned REG_WE   = REG_W - 1;   // a scan changes the control bits only if this one is 1

   // control, written
   localparam int unsigned C_HOLD   = 0;                       // 1: the chip stays in reset
   localparam int unsigned C_SEL    = C_HOLD + 1;              // N_WIRE fields of SEL_W bits
   localparam int unsigned C_ON     = C_SEL + N_WIRE * SEL_W;  // wire connected
   localparam int unsigned C_OD     = C_ON + N_WIRE;           // wire only driven low
   localparam int unsigned C_LEVEL  = C_OD + N_WIRE;           // level of the virtual driver: uio0-7, then ui3-ui7
   localparam int unsigned C_DRIVE  = C_LEVEL + N_UIO + N_UI;  // virtual driver of a uio pin is on
   localparam int unsigned C_PULLDN = C_DRIVE + N_UIO;         // an undriven uio pin reads 0 instead of 1
   localparam int unsigned C_METER  = C_PULLDN + N_UIO;        // uo pin whose rising edges are counted
   localparam int unsigned C_FLASH  = C_METER + 3;             // the chip gets the flash of the card (flash_guard)
   localparam int unsigned CTRL_W   = C_FLASH + 1;

   // status, read
   localparam logic [15:0] MAGIC    = 16'hAC07;
   localparam int unsigned EDGE_W   = 16;
   localparam int unsigned TIME_W   = 32;
   localparam int unsigned DIV_W    = 8;           // CLK_DIV of top.sv: the clock of the chip is 1200 MHz / CLK_DIV

   // Pins of the chip that are the flash while C_FLASH is 1. MISO goes to ui7 instead of its wire.
   localparam int unsigned FLASH_CS = 4;                       // uio4
   localparam int unsigned FLASH_CK = 5;                       // uio5
   localparam int unsigned FLASH_SI = 6;                       // uio6
   localparam int unsigned FLASH_SO = 4;                       // ui7, number 4 of ui3-ui7

endpackage
