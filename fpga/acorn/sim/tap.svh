// The TAP of both boards, included in the module tb: tck, tms, tdi and tdo are its, dut is top.sv, and the models of BSCANE2
// in xilinx_sim.sv look at tb.state and tb.ir.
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
      if (state == 4'd3) id_shift <= TAP_IDCODE;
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
