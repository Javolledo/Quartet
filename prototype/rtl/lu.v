// Feasibility model of the line unit: double-buffered 16-bit serialiser, two bit timers,
// start-pattern detector, 16-LUT block and CRC.
// Writing a word also stores nb, vpin, tx_crc and crc_hi next to it, and they take effect exactly at the word boundary.
// The thread writes them before the word, even while the previous word is still waiting.
module lu (
   input clk, rst_n,
   input [3:0] pin, vpin,  output [3:0] line,
   input [15:0] cfg_d, input [34:0] cfg_we,
   input [9:0] div, input [3:0] nb, input msb, tx_en, rx_en, sync_en, input [7:0] sync_pat,
   input tx_wr, input [15:0] tx_d,
   input tx_crc, crc_hi,                        // send one half of the CRC register instead of the data word
   output reg ev_txe, ev_rxf, output reg [15:0] rx_q, output [1:0] ev_f,
   input crc_we, crc_a, input [31:0] crc_d,
   input crc_init, crc_sync,                    // crc_sync: hold the seed until the start pattern arrives
   output [31:0] crc_q
);
   wire [11:0] s;  wire [31:0] crc_rev_n;
   reg [15:0] tsh, tbuf, rsh;  reg tfull, tact, hunt;  reg [3:0] tcnt, rcnt, tag;  reg [9:0] ctl;  reg [9:0] tc, rc;
   wire tend = tact && (tc == div - 10'd1), half = (tc < (div >> 1)), tbit = msb ? tsh[15] : tsh[0], stall = s[6];
   wire rend = (rc == div - 10'd1), rmid = (rc == (div >> 1));
   fabric u_fabric (clk, rst_n, {tag, 1'b0, crc_q[31], rend, rmid, tact, half, tend, tbit, pin}, s, cfg_d, cfg_we);
   crc    u_crc    (clk, rst_n, crc_we, crc_a, crc_d, crc_init | (crc_sync & hunt & !tact), s[11], s[10], crc_q, crc_rev_n);
   assign line = s[3:0], ev_f = s[9:8];
   wire [15:0] nx = msb ? {rsh[14:0], s[4]} : {s[4], rsh[15:1]};
   wire [3:0] c_nb, c_vpin;  wire c_crc, c_hi;  assign {c_nb, c_vpin, c_crc, c_hi} = ctl;   // control of the waiting word
   wire [15:0] cw = msb ? (c_hi ? crc_q[15:0] : crc_q[31:16]) : (c_hi ? crc_rev_n[31:16] : crc_rev_n[15:0]);
   wire load = tx_en && tfull && (!tact || (tend && !stall && tcnt == 0));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         tsh <= 0; tbuf <= 0; rsh <= 0; tfull <= 0; tact <= 0; hunt <= 0; tcnt <= 0; rcnt <= 0; tag <= 0; ctl <= 0;
         tc <= 0; rc <= 0; ev_txe <= 0; ev_rxf <= 0; rx_q <= 0;
      end else begin
         ev_txe <= load; ev_rxf <= 0; tfull <= tx_wr | (tfull & !load);
         if (tx_wr) begin tbuf <= tx_d; ctl <= {nb, vpin, tx_crc, crc_hi}; end
         if (load) tag <= c_vpin; else if (!tact) tag <= vpin;
         if (load) begin tsh <= c_crc ? cw : tbuf; tact <= 1; tcnt <= c_nb; tc <= 0; end
         else if (tact) begin
            tc <= tend ? 10'd0 : tc + 10'd1;
            if (tend && !stall) begin
               if (tcnt == 0) tact <= 0;
               else begin tcnt <= tcnt - 4'd1; tsh <= msb ? tsh << 1 : tsh >> 1; end
            end
         end
         rc <= (s[7] || rend) ? 10'd0 : rc + 10'd1;
         if (!rx_en) begin hunt <= sync_en; rcnt <= nb; rsh <= 16'hffff; end
         else if (s[5]) begin
            rsh <= nx;
            if (hunt) begin if ((msb ? nx[7:0] : nx[15:8]) == sync_pat) begin hunt <= 0; rcnt <= nb; end end
            else if (rcnt == 0) begin rx_q <= nx; ev_rxf <= 1; rcnt <= nb; end
            else rcnt <= rcnt - 4'd1;
         end
      end
endmodule
