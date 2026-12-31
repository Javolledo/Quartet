// Trial load for the physical flow: the feasibility models joined into one Tiny Tapeout module, with 2 SRAMs per cluster.
// It exists to measure area, congestion, timing and run time with realistic logic. It is not the chip and is not verified.
`default_nettype none
module trial_cluster #(parameter ID = 0) (
   input  wire        clk, rst_n,
   input  wire        h_req, h_we,  input  wire [11:0] h_addr,  input wire [15:0] h_wdata,
   output wire        h_gnt,        output reg  [15:0] h_rdata,
   input  wire [15:0] pin_i,
   output wire [3:0]  line0, line1,
   output wire [15:0] t_val, t_en,
   output reg         irq
);
   reg  [3:0]  run;
   wire [9:0]  im_addr;   wire [15:0] im_q, dm_q;
   wire        t_req, t_we;  wire [11:0] t_addr;  wire [15:0] t_wdata;
   wire [7:0]  ev;  wire txe0, rxf0, txe1, rxf1;  wire [1:0] f0, f1;
   reg  [15:0] t_rdata;

   // the host takes the data slots that no thread uses, and the program slots of halted threads
   reg  [1:0] turn;
   always @(posedge clk or negedge rst_n) if (!rst_n) turn <= 0; else turn <= turn + 2'd1;
   wire h_prog = h_addr[11];
   assign h_gnt = h_req & (h_prog ? !run[turn] : !t_req);
   wire        b_req   = t_req | (h_gnt & !h_prog);
   wire        b_we    = t_req ? t_we : h_we;
   wire [11:0] b_addr  = t_req ? t_addr : h_addr;
   wire [15:0] b_wdata = t_req ? t_wdata : h_wdata;

   seq #(.DAW(12)) u_seq (.clk(clk), .rst_n(rst_n), .run(run), .im_addr(im_addr), .im_data(im_q), .dm_req(t_req), .dm_we(t_we),
      .dm_addr(t_addr), .dm_wdata(t_wdata), .dm_rdata(t_rdata), .pin_i(pin_i), .pin_o(t_val), .pin_oe(t_en),
      .ev_set({f1[0], f0[0], rxf1, txe1, rxf0, txe0, 2'b00}), .ev(ev));

   wire p_host = h_gnt & h_prog;
   sram_1024x16 u_prog (.clk(clk), .en(1'b1), .we(p_host & h_we), .addr(p_host ? h_addr[9:0] : im_addr), .d(h_wdata), .q(im_q));
   sram_1024x16 u_data (.clk(clk), .en(b_req & (b_addr[11:10] == 2'd0)), .we(b_we), .addr(b_addr[9:0]), .d(b_wdata), .q(dm_q));

   // registers of the two line units
   wire io = b_req & (b_addr[11:10] == 2'd1);
   wire [1:0] sel = {io & b_addr[7], io & !b_addr[7]};
   reg  [15:0] c0 [0:3], c1 [0:3];
   integer i;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin for (i = 0; i < 4; i = i + 1) begin c0[i] <= 0; c1[i] <= 0; end run <= 0; irq <= 0; end
      else begin
         if (b_we & sel[0] & b_addr[6:2] == 5'd1) c0[b_addr[1:0]] <= b_wdata;
         if (b_we & sel[1] & b_addr[6:2] == 5'd1) c1[b_addr[1:0]] <= b_wdata;
         if (b_req & b_we & b_addr == 12'h540 & !t_req) run <= b_wdata[3:0];
         irq <= |(ev & c0[3][7:0]);
      end
   // one-hot write strobes of the configuration, straight from flip-flops, with the data held one more clock
   reg [34:0] w0, w1;  reg [15:0] wd;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin w0 <= 0; w1 <= 0; wd <= 0; end
      else begin
         for (i = 0; i < 35; i = i + 1) begin
            w0[i] <= b_we & sel[0] & b_addr[6] & b_addr[5:0] == i;
            w1[i] <= b_we & sel[1] & b_addr[6] & b_addr[5:0] == i;
         end
         if (b_we) wd <= b_wdata;
      end
   wire [31:0] crc0, crc1;  wire [15:0] rx0, rx1;
   lu u_lu0 (.clk(clk), .rst_n(rst_n), .pin({pin_i[c0[3][15:12]], pin_i[c0[3][11:8]], pin_i[c0[2][15:12]], pin_i[c0[2][11:8]]}), .vpin(c0[0][3:0]),
      .line(line0), .cfg_d(wd), .cfg_we(w0), .div(c0[1][9:0]), .nb(c0[0][7:4]), .msb(c0[1][10]), .tx_en(c0[1][11]), .rx_en(c0[1][12]),
      .sync_en(c0[1][13]), .sync_pat(c0[2][7:0]), .tx_wr(b_we & sel[0] & b_addr[6:0] == 7'd0), .tx_d(b_wdata), .tx_crc(c0[0][8]), .crc_hi(c0[0][9]),
      .ev_txe(txe0), .ev_rxf(rxf0), .rx_q(rx0), .ev_f(f0), .crc_we(b_we & sel[0] & b_addr[6:1] == 6'd1), .crc_a(b_addr[0]),
      .crc_d({c0[0], b_wdata}), .crc_init(c0[1][14]), .crc_sync(c0[1][15]), .crc_q(crc0));
   lu u_lu1 (.clk(clk), .rst_n(rst_n), .pin({pin_i[c1[3][15:12]], pin_i[c1[3][11:8]], pin_i[c1[2][15:12]], pin_i[c1[2][11:8]]}), .vpin(c1[0][3:0]),
      .line(line1), .cfg_d(wd), .cfg_we(w1), .div(c1[1][9:0]), .nb(c1[0][7:4]), .msb(c1[1][10]), .tx_en(c1[1][11]), .rx_en(c1[1][12]),
      .sync_en(c1[1][13]), .sync_pat(c1[2][7:0]), .tx_wr(b_we & sel[1] & b_addr[6:0] == 7'd0), .tx_d(b_wdata), .tx_crc(c1[0][8]), .crc_hi(c1[0][9]),
      .ev_txe(txe1), .ev_rxf(rxf1), .rx_q(rx1), .ev_f(f1), .crc_we(b_we & sel[1] & b_addr[6:1] == 6'd1), .crc_a(b_addr[0]),
      .crc_d({c1[0], b_wdata}), .crc_init(c1[1][14]), .crc_sync(c1[1][15]), .crc_q(crc1));

   // read path: registered for the line units, straight from the macro for the memory
   reg [15:0] io_q;  reg was_io;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin io_q <= 0; was_io <= 0; end
      else begin
         was_io <= io;
         case ({b_addr[7], b_addr[2:0]})
            4'h0: io_q <= rx0;  4'h1: io_q <= crc0[15:0];  4'h2: io_q <= crc0[31:16];  4'h3: io_q <= {8'd0, ev};
            4'h8: io_q <= rx1;  4'h9: io_q <= crc1[15:0];  4'hA: io_q <= crc1[31:16];  4'hB: io_q <= pin_i;
            default: io_q <= {12'd0, run};
         endcase
      end
   reg h_was_prog;
   always @(posedge clk or negedge rst_n) if (!rst_n) h_was_prog <= 0; else h_was_prog <= h_prog;
   always @* begin
      t_rdata = was_io ? io_q : dm_q;
      h_rdata = h_was_prog ? im_q : t_rdata;
   end
   wire _unused = &{1'b0, ID[0]};
endmodule

module trial_core #(parameter CLUSTERS = 1) (
   input  wire [7:0] ui_in,  output wire [7:0] uo_out,
   input  wire [7:0] uio_in, output wire [7:0] uio_out, output wire [7:0] uio_oe,
   input  wire       clk, input wire rst_n
);
   reg r1, r2;
   always @(posedge clk or negedge rst_n) if (!rst_n) begin r1 <= 0; r2 <= 0; end else begin r1 <= 1; r2 <= r1; end

   wire        h_req, h_we, h_err, miso;  wire [14:0] h_addr;  wire [15:0] h_wdata;
   wire [CLUSTERS-1:0] gnt, irq;  wire [16*CLUSTERS-1:0] rd;
   wire [8*CLUSTERS-1:0] line;  wire [16*CLUSTERS-1:0] val, en;
   wire [7:0] line8 = line[7:0] ^ (CLUSTERS > 1 ? line[8*CLUSTERS-1 -: 8] : 8'd0);
   wire [2:0] c = h_addr[14:12];
   reg  [15:0] rdata;
   integer k;
   always @* begin rdata = 0; for (k = 0; k < CLUSTERS; k = k + 1) if (c == k) rdata = rd[16*k +: 16]; end
   host #(.AW(15)) u_host (.clk(clk), .rst_n(r2), .cs_n(ui_in[0]), .sck(ui_in[1]), .mosi(ui_in[2]), .miso(miso), .req(h_req), .we(h_we),
      .addr(h_addr), .wdata(h_wdata), .gnt(|gnt), .rdata(rdata), .err(h_err));
   genvar i;
   generate for (i = 0; i < CLUSTERS; i = i + 1) begin : g
      trial_cluster #(.ID(i)) u (.clk(clk), .rst_n(r2), .h_req(h_req & c == i), .h_we(h_we), .h_addr(h_addr[11:0]), .h_wdata(h_wdata),
         .h_gnt(gnt[i]), .h_rdata(rd[16*i +: 16]), .pin_i({3'd0, ui_in[7:3], uio_in}), .line0(line[8*i +: 4]), .line1(line[8*i+4 +: 4]),
         .t_val(val[16*i +: 16]), .t_en(en[16*i +: 16]), .irq(irq[i]));
   end endgenerate

   // pin matrix: every thread action changes one pin per clock here, taken from the outputs of the sequencers in turn
   reg [3:0] n;  always @(posedge clk or negedge r2) if (!r2) n <= 0; else n <= n + 4'd1;
   reg [13:0] pw;  reg [15:0] pd;
   always @(posedge clk or negedge r2)
      if (!r2) begin pw <= 0; pd <= 0; end
      else begin
         for (k = 0; k < 14; k = k + 1) pw[k] <= h_req & h_we & h_addr[11:4] == 8'h50 & h_addr[3:0] == k;
         if (h_req & h_we) pd <= h_wdata;
      end
   wire [13:0] po, pe;
   wire [15:0] v = val[15:0] ^ val[16*CLUSTERS-1 -: 16], e = en[15:0] | en[16*CLUSTERS-1 -: 16];
   pins u_pins (.clk(clk), .rst_n(r2), .cmd(1'b1), .cmd_val(v[n]), .cmd_en(e[n]), .cmd_pin(n), .cmd_thread({1'b0, n[1:0]}),
      .line(line8), .cfg_d(pd), .cfg_we(pw), .pin_o(po), .pin_oe(pe));
   assign uio_out = po[7:0], uio_oe = pe[7:0];
   assign uo_out = {po[13:10], miso, |irq | h_err, po[9:8]};
endmodule
