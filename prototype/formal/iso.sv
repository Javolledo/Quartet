// Isolation of thread 0. Two copies of the sequencer run with the same thread 0 and with threads 1 to 3
// completely free: other instructions, other data, halted or not. Nothing that belongs to thread 0 may differ.
// Thread 0 may only see its own instructions, its own load data, the pins and the event flags.
module iso (
   input clk, rst_n, run0,  input [2:0] run_a, run_b,
   input [15:0] ins_a, ins_b, dat_a, dat_b, pin_i,  input [7:0] ev_set
);
   wire [9:0] ia_a, ia_b, da_a, da_b;  wire rq_a, rq_b, we_a, we_b;  wire [15:0] dw_a, dw_b, po_a, po_b, oe_a, oe_b;
   wire [7:0] ev_a, ev_b, slot_a, slot_b;  wire [47:0] sh_a, sh_b;  wire [187:0] t0_a, t0_b;
   wire [5:0] pd_a, pd_b;  wire [58:0] x_a, x_b;  wire [20:0] w_a, w_b;
   seq a (.clk(clk), .rst_n(rst_n), .run({run_a, run0}), .im_addr(ia_a), .im_data(ins_a), .dm_req(rq_a), .dm_we(we_a), .dm_addr(da_a),
          .dm_wdata(dw_a), .dm_rdata(dat_a), .pin_i(pin_i), .pin_o(po_a), .pin_oe(oe_a), .ev_set(ev_set), .ev(ev_a),
          .f_slot(slot_a), .f_shared(sh_a), .f_t0(t0_a), .f_pend(pd_a), .f_x(x_a), .f_w(w_a));
   seq b (.clk(clk), .rst_n(rst_n), .run({run_b, run0}), .im_addr(ia_b), .im_data(ins_b), .dm_req(rq_b), .dm_we(we_b), .dm_addr(da_b),
          .dm_wdata(dw_b), .dm_rdata(dat_b), .pin_i(pin_i), .pin_o(po_b), .pin_oe(oe_b), .ev_set(ev_set), .ev(ev_b),
          .f_slot(slot_b), .f_shared(sh_b), .f_t0(t0_b), .f_pend(pd_b), .f_x(x_b), .f_w(w_b));
   wire [1:0] f = slot_a[7:6], d = slot_a[5:4], x = slot_a[3:2], w = slot_a[1:0];

   always @* begin
`ifndef BREAK
      if (d == 0) assume (ins_a == ins_b);
`endif
      if (w == 0) assume (dat_a == dat_b);
      assume (ev_a == ev_b);                    // events are the only channel between threads

      assert (slot_a == slot_b && d == f - 2'd1 && x == f - 2'd2 && w == f - 2'd3);
      assert (sh_a == sh_b);                    // timebase and synchronised pins
      assert (t0_a == t0_b);                    // program counter, deadline, zero flag and registers
      if (t0_a[187]) assert (pd_a == pd_b);     // timed pin action
      if (x == 0) begin
         assert (x_a == x_b);
         assert (rq_a == rq_b && we_a == we_b);
         if (rq_a) assert (da_a == da_b && dw_a == dw_b);
      end
      if (w == 0) assert (w_a == w_b);
      if (f == 0) assert (ia_a == ia_b);
   end
endmodule
