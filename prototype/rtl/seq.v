// Feasibility model: four threads take turns on one 16-bit datapath.
// One instruction starts every clock, so each thread runs one instruction every 4 clocks.
// Slots: F fetch, D operand read, X execute and bus request, W register write.
module seq #(parameter DAW = 10) (
   input             clk, rst_n,
   input      [3:0]  run,                       // 0: thread halted, returns to its entry point
   output     [9:0]  im_addr,  input  [15:0] im_data,
   output            dm_req, dm_we,
   output [DAW-1:0]  dm_addr,  output [15:0] dm_wdata,  input [15:0] dm_rdata,
   input      [15:0] pin_i,
   output reg [15:0] pin_o, pin_oe,
   input      [7:0]  ev_set,   output reg [7:0] ev
`ifdef FORMAL
   , output [7:0] f_slot, output [47:0] f_shared, output [187:0] f_t0, output [5:0] f_pend, output [58:0] f_x, output [20:0] f_w
`endif
);
   integer i;
   reg [1:0] tF, tD, tX, tW;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin tF <= 0; tD <= 3; tX <= 2; tW <= 1; end
      else        begin tF <= tF + 2'd1; tD <= tF; tX <= tD; tW <= tX; end

   reg [15:0] now, p1, p2;                      // timebase and two-flop input synchroniser
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin now <= 0; p1 <= 0; p2 <= 0; end
      else        begin now <= now + 16'd1; p1 <= pin_i; p2 <= p1; end

   // per-thread state
   reg [9:0]  pc [0:3];
   reg [15:0] dl [0:3];                         // deadline
   reg        z  [0:3];
   reg        pv [0:3], po [0:3], pe [0:3];     // pin action waiting for the deadline
   reg [3:0]  pidx [0:3];
   reg [15:0] rf [0:31];                        // {thread, r0..r5, r6 = shift out, r7 = shift in}

   assign im_addr = pc[tF];

   // D
   wire [15:0] ir = im_data;
   wire [2:0]  rb = (ir[15:12] == 4'h6) ? 3'd6 : (ir[15:12] == 4'h7) ? 3'd7 : ir[8:6];
   reg  [15:0] xir, xa, xb;  reg xv;  reg [9:0] xpc;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin xir <= 0; xa <= 0; xb <= 0; xv <= 0; xpc <= 0; end
      else begin xir <= ir; xv <= run[tD]; xpc <= pc[tD]; xa <= rf[{tD, ir[11:9]}]; xb <= rf[{tD, rb}]; end

   // X
   wire [3:0]  op   = xir[15:12];
   wire [3:0]  pi   = xir[11:8];
   wire        pinv = p2[pi];
   wire [15:0] late = now - dl[tX];
   wire        due  = !late[15];
   wire        evh  = |(ev & xir[7:0]);
   reg [15:0]  res, dln;  reg [2:0] wd;
   reg we, hold, take, ld, pset, pval, pen, ptim, dlw, tw, tz;
   always @* begin
      res = 0; we = 0; wd = xir[11:9]; hold = 0; take = 0; ld = 0;
      pset = 0; pval = 0; pen = 1; ptim = 0; dlw = 0; dln = 0; tw = 0; tz = 0;
      case (op)
         4'h1: begin we = 1; res = xir[8] ? {xir[7:0], xa[7:0]} : {8'd0, xir[7:0]}; end
         4'h2: begin we = 1; res = xa + {{8{xir[7]}}, xir[7:0]}; end
         4'h3: begin we = 1; if (xir[3]) res = now; else case (xir[2:0])
                  0: res = xa + xb;  1: res = xa - xb;  2: res = xa & xb;  3: res = xa | xb;
                  4: res = xa ^ xb;  5: res = xb;       6: res = xa << 1;  7: res = xa >> 1; endcase end
         4'h4: case (xir[11:9]) 0: take = 1; 1: take = z[tX]; 2: take = !z[tX]; 3: take = due; default: take = 0; endcase
         4'h5: begin we = 1; res = xa - 16'd1; take = (xa != 16'd1); end
         4'h6: begin we = 1; wd = 6; res = xir[7] ? {xb[14:0], 1'b0} : {1'b0, xb[15:1]};
                  pset = 1; pval = xir[7] ? xb[15] : xb[0]; pen = xir[4] ? !pval : 1'b1; ptim = xir[6]; end
         4'h7: begin we = 1; wd = 7; res = xir[7] ? {xb[14:0], pinv} : {pinv, xb[15:1]}; end
         4'h8: begin pset = 1; pval = xir[7]; pen = xir[6]; ptim = xir[5]; end
         4'h9: begin hold = (pinv != xir[7]) & !(xir[6] & due); tw = xir[6]; tz = (pinv != xir[7]); end
         4'hA: begin hold = !due; dlw = due; dln = dl[tX] + xa; end
         4'hB: begin we = 1; ld = 1; end
         4'hE: begin dlw = 1; dln = now + xa; end
         4'hF: begin hold = !evh & !(xir[8] & due); tw = 1; tz = !evh; end
         default: ;
      endcase
   end
   assign dm_req = xv && (op == 4'hB || op == 4'hC), dm_we = xv && (op == 4'hC);
   assign dm_addr = xb[DAW-1:0] + {{(DAW-6){1'b0}}, xir[5:0]}, dm_wdata = xa;

   reg wv, wld;  reg [2:0] wwd;  reg [15:0] wres;
   wire [9:0] pcn = hold ? xpc : take ? xpc + {xir[8], xir[8:0]} : xpc + 10'd1;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         for (i = 0; i < 4; i = i + 1) begin
            pc[i] <= {i[1:0], 8'd0}; dl[i] <= 0; z[i] <= 0; pv[i] <= 0; pidx[i] <= 0; po[i] <= 0; pe[i] <= 0; end
         pin_o <= 16'hffff; pin_oe <= 0; ev <= 0; wv <= 0; wld <= 0; wwd <= 0; wres <= 0;
      end else begin
         ev <= ev | ev_set; wv <= xv & we & !hold; wld <= ld; wwd <= wd; wres <= res;
         for (i = 0; i < 4; i = i + 1)
            if (pv[i] && now == dl[i]) begin pin_o[pidx[i]] <= po[i]; pin_oe[pidx[i]] <= pe[i]; pv[i] <= 0; end
         if (xv) begin
            pc[tX] <= pcn;
            if (we & !ld)    z[tX] <= (res == 0);
            if (tw & !hold)  z[tX] <= tz;
            if (dlw)         dl[tX] <= dln;
            if (pset && ptim) begin pv[tX] <= 1; pidx[tX] <= pi; po[tX] <= pval; pe[tX] <= pen; end
            if (pset && !ptim) begin pin_o[pi] <= pval; pin_oe[pi] <= pen; end
            if (op == 4'h0 && xir[9]) ev <= ev | ev_set | xir[7:0];
            if (op == 4'hF && !hold)  ev <= (ev & ~xir[7:0]) | ev_set;   // an event arriving now is kept
         end
         for (i = 0; i < 4; i = i + 1) if (!run[i]) begin pc[i] <= {i[1:0], 8'd0}; pv[i] <= 0; end
      end

   // W
   always @(posedge clk or negedge rst_n)
      if (!rst_n)  for (i = 0; i < 32; i = i + 1) rf[i] <= 0;
      else if (wv) rf[{tW, wwd}] <= wld ? dm_rdata : wres;

`ifdef FORMAL
   assign f_slot = {tF, tD, tX, tW}, f_shared = {now, p1, p2}, f_pend = {pidx[0], po[0], pe[0]};
   assign f_t0 = {pv[0], pc[0], dl[0], z[0], 32'd0, rf[0], rf[1], rf[2], rf[3], rf[4], rf[5], rf[6], rf[7]};
   assign f_x = {xv, xir, xa, xb, xpc}, f_w = {wv, wld, wwd, wres};
`endif
endmodule
