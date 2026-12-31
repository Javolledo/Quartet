// Line unit of docs/spec.md, section 9, without its bus. Only for the simulations of this study, written from the text.
// The registers are ports. Not here: CRC words, the seed and polynomial registers, MORE, PSEL, CAP and the errors.
module lu #(parameter CFG = 1) (
   input clk, rst_n, faben, txen, rxen, msb, hunt_en, align, txsync,          // fields of CTRL
   input [3:0] rxnb, pin, input [11:0] div, mid, input [7:0] sync,
   input txd_we, input [15:0] txd, input [3:0] txc_bits, txc_tag,
   input [15:0] cfg_d, input [CFG-1:0] cfg_we,
   output [3:0] line, output reg ev_txe, ev_rxf, output [1:0] ev, output reg [15:0] rxd, output reg [3:0] rlen,
   input crc_load, input [31:0] poly, output reg [31:0] crc
);
   wire [13:0] s;                               // the order of fab_out_t. Bit 13 does not exist in the chip
   reg  [15:0] tbuf, tsh, rsh;  reg [7:0] tctl;  reg [3:0] tpos, tcnt, tag, rcnt, rnb;  reg [11:0] tc, rc;
   reg  tfull, tact, ron, hunt;
   wire rx_bit = s[4], rx_valid = s[5], tx_stall = s[6], restart = s[7], crc_bit = s[10], crc_valid = s[11], rx_cut = s[12];
   wire rx_end = (rc == div - 12'd1), rx_mid = (rc == mid);
   wire tx_end = tact && (txsync ? rx_end : tc == div - 12'd1), tx_half = (txsync ? rc : tc) < mid;
   wire [3:0] size = (rcnt == 0) ? rxnb : rnb;
   wire flush = restart && align;
   wire load = txen && tfull && !flush && (tact ? tx_end && !tx_stall && tcnt == 0 : !txsync || rx_end);
   assign line = s[3:0], ev = s[9:8];
   lu_block #(.CFG(CFG)) u_block (.clk(clk), .rst_n(rst_n), .en(faben), .s(s), .cfg_d(cfg_d), .cfg_we(cfg_we),
      .x({tag, !hunt && rcnt == size, hunt, crc[31], rx_end, rx_mid, tact, tx_half, tx_end, tsh[tpos], pin}));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         {tbuf, tctl, tsh, tpos, tcnt, tag, tc, tfull, tact, ev_txe} <= 0;
      end else begin
         ev_txe <= 0;
         if (!txen || flush) begin tact <= 0; tfull <= 0; tc <= 0; ev_txe <= tfull; end
         else if (load) begin
            tsh <= tbuf; tcnt <= tctl[3:0]; tag <= tctl[7:4]; tpos <= msb ? tctl[3:0] : 4'd0; tc <= 0; tact <= 1; tfull <= 0; ev_txe <= 1;
         end else if (tact) begin
            tc <= tx_end ? 12'd0 : tc + 12'd1;
            if (tx_end && !tx_stall) begin
               if (tcnt == 0) tact <= 0;
               else begin tcnt <= tcnt - 4'd1; tpos <= msb ? tpos - 4'd1 : tpos + 4'd1; end
            end
         end
         if (!tact && !load) tag <= txc_tag;
         if (txd_we && txen) begin tbuf <= txd; tctl <= {txc_tag, txc_bits}; tfull <= 1; end
      end
   reg  [15:0] nx;                              // rsh with the bit of this clock
   always @* begin nx = rsh; if (rx_valid) begin if (msb || hunt) nx = {rsh[14:0], rx_bit}; else nx[rcnt] = rx_bit; end end
   wire [4:0] n = rcnt + rx_valid;
   wire done = ron && !flush && !hunt && ((rx_valid && rcnt == size) || (rx_cut && n > 0));
   wire [7:0] seen = msb ? nx[7:0] : {nx[0], nx[1], nx[2], nx[3], nx[4], nx[5], nx[6], nx[7]};
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         {rc, ron, hunt, rsh, rcnt, rnb, rxd, rlen, ev_rxf} <= 0;
      end else begin
         rc <= (restart || rx_end) ? 12'd0 : rc + 12'd1;  ron <= rxen;  ev_rxf <= done;
         if (!ron || flush) begin hunt <= hunt_en; rcnt <= 0; end
         else if (hunt) begin
            rsh <= nx;
            if (rx_valid) begin if (rcnt < 7) rcnt <= rcnt + 4'd1; else if (seen == sync) begin hunt <= 0; rcnt <= 0; end end
         end else begin
            rsh <= nx;  rnb <= size;  rcnt <= done ? 4'd0 : n[3:0];
            if (done) begin rxd <= nx & ~(16'hFFFE << (n - 5'd1)); rlen <= n - 5'd1; end
         end
      end
   always @(posedge clk or negedge rst_n)
      if (!rst_n) crc <= 0;
      else if (crc_load) crc <= 32'hffffffff;
      else if (crc_valid) crc <= {crc[30:0], 1'b0} ^ ((crc[31] ^ crc_bit) ? poly : 32'd0);
endmodule
