// Wires shared by several devices. Each device has its own value and enable for every wire.
// From Python: dut.pin[3].w is wire 3, dut.pin[3].dev[1].out and .en are the driver of device 1 on it.
// A wire that nobody drives goes to the level `pull`. If it was low, it takes `rise` ns to go up: the resistor of an
// open-drain bus. If it was already high it stays high without moving.
`timescale 1ns/1ps
module wires #(parameter WIRES = 8, parameter DEVICES = 4);
   genvar i, d;
   generate for (i = 0; i < WIRES; i = i + 1) begin : pin
      reg  pull = 1'b1;
      real rise = 0.0;
      wire [DEVICES-1:0] used;
      wire line;                                   // what the drivers do: z when nobody drives
      for (d = 0; d < DEVICES; d = d + 1) begin : dev
         reg out = 1'b1, en = 1'b0;
         assign line = en ? out : 1'bz;
         assign used[d] = en;
      end
      reg  last = 1'b1;                            // last level that a driver gave
      always @(line) if (line === 1'b0 || line === 1'b1) last = line;
      wire charged;                                // free for long enough for the resistor to raise it
      assign #(rise, 0) charged = pull && (used == 0);
      wire node;
      assign node = line;
      assign (weak1, weak0) node = pull && (last || charged);
      wire w;                                      // the level alone: a change of strength in node is not an edge
      assign w = node;
   end endgenerate
endmodule
