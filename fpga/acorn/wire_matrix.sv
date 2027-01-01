// ----------------------------------------------------------------------------
// Module    : wire_matrix
// Purpose   : connects the four Pi wires, and a virtual driver for the other pins, to the pins of the chip.
// Interface : ctrl_i comes from jtag_regs. A wire that is not connected is released, which is the state after
//             configuration. A uio pin that the chip drives reads its own level, as on the chip. Else it reads the
//             wire, if one is connected to it, else the virtual driver, else the virtual pull. pad_i is
//             asynchronous: the synchronisers of the chip are behind uio_in_o and ui_o.
// Latency   : from the chip to a wire, one clock more than on the chip (rule S-05). From a wire to the chip, none.
// ----------------------------------------------------------------------------
module wire_matrix (
   input  logic                         clk,
   input  logic                         rst_n,
   input  logic [acorn_pkg::CTRL_W-1:0] ctrl_i,
   input  logic [acorn_pkg::N_UO-1:0]   uo_i,
   input  logic [acorn_pkg::N_UIO-1:0]  uio_out_i,
   input  logic [acorn_pkg::N_UIO-1:0]  uio_oe_i,
   input  logic [acorn_pkg::N_WIRE-1:0] pad_i,
   output logic [acorn_pkg::N_WIRE-1:0] pad_o,
   output logic [acorn_pkg::N_WIRE-1:0] pad_t_o,     // 1: released
   output logic [acorn_pkg::N_UIO-1:0]  uio_in_o,
   output logic [acorn_pkg::N_UI-1:0]   ui_o         // ui3 to ui7
);

   localparam int unsigned N_WIRE = acorn_pkg::N_WIRE;
   localparam int unsigned N_UIO  = acorn_pkg::N_UIO;
   localparam int unsigned N_UI   = acorn_pkg::N_UI;
   localparam int unsigned SEL_W  = acorn_pkg::SEL_W;

   logic [N_WIRE-1:0]         on, od;
   logic [N_WIRE-1:0]         out_next, t_next, out_q, t_q;
   logic [N_UIO+N_UI-1:0]     linked, wired;       // pins 0 to 12: a wire is on it, and the level of the wires

   assign on = ctrl_i[acorn_pkg::C_ON +: N_WIRE];
   assign od = ctrl_i[acorn_pkg::C_OD +: N_WIRE];

   for (genvar w = 0; w < N_WIRE; w++) begin : g_wire
      logic [SEL_W-1:0] sel;
      logic             level, drive;

      assign sel = ctrl_i[acorn_pkg::C_SEL + w * SEL_W +: SEL_W];

      // Numbers of the uo pins in the order of the selector: 0, 1, 4, 5, 6, 7.
      always_comb begin : p_source
         level = 1'b0;
         drive = 1'b0;
         if (on[w]) begin
            if (sel < SEL_W'(acorn_pkg::SEL_UI)) begin
               level = uio_out_i[sel[2:0]];
               drive = uio_oe_i[sel[2:0]];
            end else begin
               drive = 1'b1;
               case (sel)
                  SEL_W'(acorn_pkg::SEL_UO + 0): level = uo_i[0];   // waive L-08: table of the selector
                  SEL_W'(acorn_pkg::SEL_UO + 1): level = uo_i[1];   // waive L-08: table of the selector
                  SEL_W'(acorn_pkg::SEL_UO + 2): level = uo_i[4];   // waive L-08: table of the selector
                  SEL_W'(acorn_pkg::SEL_UO + 3): level = uo_i[5];   // waive L-08: table of the selector
                  SEL_W'(acorn_pkg::SEL_UO + 4): level = uo_i[6];   // waive L-08: table of the selector
                  SEL_W'(acorn_pkg::SEL_UO + 5): level = uo_i[7];   // waive L-08: table of the selector
                  default:    drive = 1'b0;        // an input of the chip, or nothing
               endcase
            end
         end
      end

      assign out_next[w] = level && !od[w];
      assign t_next[w]   = !drive || (od[w] && level);
   end

   for (genvar p = 0; p < N_UIO + N_UI; p++) begin : g_pin
      logic [N_WIRE-1:0] here;

      for (genvar w = 0; w < N_WIRE; w++) begin : g_here
         assign here[w] = on[w] && (ctrl_i[acorn_pkg::C_SEL + w * SEL_W +: SEL_W] == SEL_W'(p));
      end
      assign linked[p] = |here;
      assign wired[p]  = &(pad_i | ~here);         // two wires on one pin: wired and
   end

   for (genvar k = 0; k < N_UIO; k++) begin : g_uio
      logic virt;

      assign virt        = ctrl_i[acorn_pkg::C_DRIVE + k] ? ctrl_i[acorn_pkg::C_LEVEL + k]
                                                          : !ctrl_i[acorn_pkg::C_PULLDN + k];
      assign uio_in_o[k] = uio_oe_i[k] ? uio_out_i[k] : (linked[k] ? wired[k] : virt);
   end

   for (genvar n = 0; n < N_UI; n++) begin : g_ui
      assign ui_o[n] = linked[N_UIO + n] ? wired[N_UIO + n] : ctrl_i[acorn_pkg::C_LEVEL + N_UIO + n];
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         out_q <= '0;
         t_q   <= '1;
      end else begin
         out_q <= out_next;
         t_q   <= t_next;
      end
   end

   assign pad_o   = out_q;
   assign pad_t_o = t_q;

endmodule
