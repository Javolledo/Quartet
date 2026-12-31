// Programmable block of the line unit, for any structure of tools/structure.py. The sizes and tables come from structure.vh.
// Two combinational levels: only LUTs FIRST and above may read the LUTs below FIRST, so no configuration can make a loop.
// Position 0 of every output and control selector is the constant 0, so an all-zero configuration does nothing.
// en = 0 holds the flip-flops at 0 from the next clock.
module lu_core (clk, rst_n, en, x, s, c);
`include "structure.vh"
   input clk, rst_n, en;  input [NX-1:0] x;  output [13:0] s;
   input [16*WORDS-1:0] c;                      // the whole configuration, bit 0 is bit 0 of word 0. See Structure.layout
   reg  [N-1:0] r;                              // flip-flop of each element
   wire [N-1:0] lut, y;                         // LUT output, and the one of the two that the outputs see
   wire [5*(CNT ? CNT : 1)-1:0] cq;             // {tc, q[3:0]} of each counter
   wire [CTL:0] ctl;                            // control inputs: enable and clear of each counter, then the shared clock enables
   wire [NS-1:0] src1, src2;                    // what the first and the second level can see
   genvar i, k, j;
   assign src1[NX-1:0] = x, src2[NX-1:0] = x;
   generate
      if (DUAL) begin : g_dual
         assign src2[NX+N +: FIRST] = lut[FIRST-1:0], src2[NX +: N] = r, src1[NX+N +: FIRST] = {FIRST{1'b0}}, src1[NX +: N] = r;
      end else begin : g_single
         assign src2[NX +: N] = {r[N-1:FIRST], y[FIRST-1:0]}, src1[NX +: N] = r;
      end
      if (CNT) begin : g_cq assign src1[NS-1 -: 5*CNT] = cq, src2[NS-1 -: 5*CNT] = cq; end
      for (i = 0; i < N; i = i + 1) begin : g_le
         wire [(1<<K)+K*SEL-1:0] b = c[i*STRIDE +: (1<<K)+K*SEL];     // {input selectors, truth table}
         wire [NS-1:0] src;
         wire [K-1:0] a;
         if (i < FIRST) begin : g_1 assign src = src1; end else begin : g_2 assign src = src2; end
         for (k = 0; k < K; k = k + 1) begin : g_in
            wire [W-1:0] v;
            for (j = 0; j < W; j = j + 1) begin : g_m assign v[j] = src[XT[((i*K+k)*W+j)*8 +: 8]]; end
            assign a[k] = v[b[(1<<K)+k*SEL +: SEL]];
         end
         assign lut[i] = b[a];
         assign y[i] = ((i < FIRST || OUT2) && c[COMB+i]) ? lut[i] : r[i];
         wire go;
         if (CE) begin : g_ce
            wire [CE:0] e = {ctl[2*CNT +: CE], 1'b1};
            assign go = e[c[CEAT+i*CESEL +: CESEL]];
         end else begin : g_no assign go = 1'b1; end
         always @(posedge clk or negedge rst_n) if (!rst_n) r[i] <= 1'b0; else if (!en) r[i] <= 1'b0; else if (go) r[i] <= lut[i];
      end
      for (i = 0; i < 14; i = i + 1) begin : g_out
         if (i < NO) begin : g_used
            localparam AT = OAT[i*16 +: 16];    // first bit of its selector. The inversion bit comes after it
            localparam S = (i == 4) ? OSEL4 : OSEL, D = (i == 4 && BYPASS) ? 2 : 0;
            wire [(1<<S)-1:0] v;
            assign v[0] = 1'b0;
            for (j = 0; j < OC; j = j + 1) begin : g_m assign v[j+1] = y[OT[(i*OC+j)*8 +: 8]]; end
            for (j = OC+D+1; j < (1<<S); j = j + 1) begin : g_nothing assign v[j] = 1'b0; end
            assign s[i] = v[c[AT +: S]] ^ (INV[i] ? c[AT+S] : 1'b0);
            if (D) begin : g_direct assign v[OC+1] = x[17], v[OC+2] = x[18]; end
         end else begin : g_none assign s[i] = 1'b0; end
      end
      for (i = 0; i < CTL; i = i + 1) begin : g_ctl
         localparam AT = LAT[i*16 +: 16];
         wire [CC:0] v;
         assign v[0] = 1'b0;
         for (j = 0; j < CC; j = j + 1) begin : g_m assign v[j+1] = src2[CT[(i*CC+j)*8 +: 8]]; end
         assign ctl[i] = v[c[AT +: CSEL]] ^ c[AT+CSEL];
      end
      assign ctl[CTL] = 1'b0;
      for (i = 0; i < CNT; i = i + 1) begin : g_cnt
         wire [5:0] m = c[KAT[i*16 +: 16] +: 6];         // {clear needs enable, saturate, limit}
         reg  [3:0] q;
         wire up = ctl[2*i], clr = ctl[2*i+1], tc = (q == m[3:0]);
         always @(posedge clk or negedge rst_n)
            if (!rst_n)                q <= 4'd0;
            else if (!en)              q <= 4'd0;
            else if (clr & (up | !m[5])) q <= 4'd0;
            else if (up)               q <= !tc ? q + 4'd1 : m[4] ? q : 4'd0;
         assign cq[5*i +: 5] = {tc, q};
      end
      if (!CNT) begin : g_nc assign cq = 5'd0; end
   endgenerate
`ifdef PROVE
   wire [N-1:0] r_n = ~r;                       // for the registers of a function that start at 1
   wire [(CNT ? CNT : 1)-1:0] in_range;         // a hard counter never passes its limit
   generate if (CNT) for (i = 0; i < CNT; i = i + 1) begin : g_range assign in_range[i] = (cq[5*i +: 4] <= c[KAT[i*16 +: 16] +: 4]); end
            else assign in_range = 1'b1; endgenerate
`endif
endmodule

// The whole block: pin_q, the configuration storage with one strobe per word, and the outputs at 0 while en = 0.
module lu_block #(parameter CFG = 1) (input clk, rst_n, en, input [16:0] x, output [13:0] s, input [15:0] cfg_d, input [CFG-1:0] cfg_we);
`include "structure.vh"
   wire [16*WORDS-1:0] c;
   genvar i;
   generate for (i = 0; i < 16*WORDS; i = i + 1) begin : g_cfg
      if (USED[i]) begin : g_bit
`ifdef CONFIG_CELL
         cfg_cell u (.we(cfg_we[i/16]), .d(cfg_d[i%16]), .rst_n(rst_n), .q(c[i]));     // counted apart: flip-flop, latch or own cell
`else
         reg q;
         always @(posedge clk or negedge rst_n) if (!rst_n) q <= 1'b0; else if (cfg_we[i/16]) q <= cfg_d[i%16];
         assign c[i] = q;
`endif
      end else begin : g_no assign c[i] = 1'b0; end
   end endgenerate
   reg [1:0] pin_q;                             // it also runs while en = 0, so that a pin at 1 is not an edge in the first clock
   always @(posedge clk or negedge rst_n) if (!rst_n) pin_q <= 2'b0; else pin_q <= x[1:0];
   wire [18:0] xq = {pin_q, x};
   wire [13:0] raw;
   lu_core u_core (.clk(clk), .rst_n(rst_n), .en(en), .x(xq[NX-1:0]), .s(raw), .c(c));
   assign s = raw & {14{en}};
endmodule
