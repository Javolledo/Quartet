// top.sv between a JTAG adapter (tck, tms, tdi, tdo) and the four wires of the Pi, which are wires.v.
`timescale 1ns/1ps

module tb #(
   parameter integer CLK_DIV = 40                  // of top.sv: the chip runs at 1200 MHz / CLK_DIV
);
   reg  tck = 1'b0, tms = 1'b1, tdi = 1'b0;
   reg  tdo = 1'b0;
   reg  clk200 = 1'b0;
   wire [3:0] led;

   always #2.5 clk200 = !clk200;

   wires #(.WIRES(4), .DEVICES(2)) bus();
   // The flash of the card: 0 CS, 1 CCLK, 2 MOSI, 3 MISO, 4 WP, 5 HOLD. Device 0 is the model.
   wires #(.WIRES(6), .DEVICES(1)) flash();
   assign flash.pin[1].node = dut.u_startup.cclk;

   top #(.CLK_DIV(CLK_DIV)) dut (
      .clk200_p_i(clk200),
      .clk200_n_i(~clk200),
      .pi_io({bus.pin[3].node, bus.pin[2].node, bus.pin[1].node, bus.pin[0].node}),
      .led_o(led),
      .flash_cs_n_o(flash.pin[0].node),
      .flash_mosi_o(flash.pin[2].node),
      .flash_miso_i(flash.pin[3].node),
      .flash_wp_n_o(flash.pin[4].node),
      .flash_hold_n_o(flash.pin[5].node)
   );

   // IEEE 1149.1 TAP of a 7-series device: 6 bits of instruction, IDCODE after reset.
   // States: 0 reset, 1 idle, 2-8 the DR column (select, capture, shift, exit1, pause, exit2, update), 9-15 the IR one.
   reg [3:0]  state = 4'd0;
   reg [5:0]  ir = 6'h09, ir_shift = 6'd0;
   reg [31:0] id_shift = 32'd0;
   reg        bypass = 1'b0;

   function [3:0] next_state(input [3:0] s, input m);
      case (s)
         4'd0:  next_state = m ? 4'd0 : 4'd1;
         4'd1:  next_state = m ? 4'd2 : 4'd1;
         4'd2:  next_state = m ? 4'd9 : 4'd3;
         4'd3:  next_state = m ? 4'd5 : 4'd4;
         4'd4:  next_state = m ? 4'd5 : 4'd4;
         4'd5:  next_state = m ? 4'd8 : 4'd6;
         4'd6:  next_state = m ? 4'd7 : 4'd6;
         4'd7:  next_state = m ? 4'd8 : 4'd4;
         4'd8:  next_state = m ? 4'd2 : 4'd1;
         4'd9:  next_state = m ? 4'd0 : 4'd10;
         4'd10: next_state = m ? 4'd12 : 4'd11;
         4'd11: next_state = m ? 4'd12 : 4'd11;
         4'd12: next_state = m ? 4'd15 : 4'd13;
         4'd13: next_state = m ? 4'd14 : 4'd13;
         4'd14: next_state = m ? 4'd15 : 4'd11;
         default: next_state = m ? 4'd2 : 4'd1;
      endcase
   endfunction

   always @(posedge tck) begin
      if (state == 4'd0) ir <= 6'h09;
      if (state == 4'd3) id_shift <= 32'h13636093;
      if (state == 4'd4) begin
         id_shift <= {tdi, id_shift[31:1]};
         bypass   <= tdi;
      end
      if (state == 4'd10) ir_shift <= 6'b000001;
      if (state == 4'd11) ir_shift <= {tdi, ir_shift[5:1]};
      if (state == 4'd15) ir <= ir_shift;
      state <= next_state(state, tms);
   end

   // TDO changes on the falling edge.
   always @(negedge tck) begin
      if (state == 4'd11) tdo <= ir_shift[0];
      else if (ir == 6'h02) tdo <= dut.u_bscan_host.TDO;
      else if (ir == 6'h03) tdo <= dut.u_bscan_regs.TDO;
      else if (ir == 6'h09) tdo <= id_shift[0];
      else tdo <= bypass;
   end
endmodule
