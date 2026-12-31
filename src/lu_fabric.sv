// ----------------------------------------------------------------------------
// Module    : lu_fabric
// Purpose   : eFPGA of a line unit (spec, section 10): elements of one LUT and one flip-flop in two levels, one counter, and
//             the selectors between them. Every connection below is a rule of that section, not a table.
// Interface : en_i = 0 holds the flip-flops and the outputs at 0. cfg_we_i has one strobe per word, straight from flip-flops,
//             and goes only to cfg_word, which needs that.
// Latency   : chosen by the program: from the same clock to one clock more per flip-flop in the path.
// ----------------------------------------------------------------------------
module lu_fabric #(
   parameter int unsigned N_LUT = 16,              // TAPS below is for this number
   parameter int unsigned N_CFG = 39               // configuration words
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      en_i,
   input  quartet_pkg::fab_in_t      in_i,
   output quartet_pkg::fab_out_t     out_o,
   input  logic [N_CFG-1:0]          cfg_we_i,     // one bit per word, straight from flip-flops
   input  logic [15:0]               cfg_data_i
);

   localparam int unsigned N_FIRST    = N_LUT / 2; // elements 0 to N_FIRST - 1 are the first level
   localparam int unsigned N_OUT      = 13;        // bits of fab_out_t
   localparam int unsigned N_LINE     = 4;         // the first outputs are the lines. Only they can be inverted
   localparam int unsigned OUT_RX_BIT = 4;         // the output that can also take a pin directly
   localparam int unsigned CNT_W      = 4;

   // Inputs of an element. The same number of inputs, of groups and of signals in a group
   localparam int unsigned N_IN       = 4;
   localparam int unsigned SEL_W      = 4;
   localparam int unsigned N_CHOICE   = 1 << SEL_W;
   localparam int unsigned N_PAIR     = 2;                              // signals of each group that an input can take
   localparam int unsigned AT_POOL    = N_IN * N_PAIR;                  // first choice that comes from the pool
   localparam int unsigned N_RX       = 3;                              // rx_last, rx_hunt, crc_msb
   localparam int unsigned N_POOL     = CNT_W + 1 + N_RX + N_LUT;       // counter and its end, those three, the elements
   localparam int unsigned N_OWN      = N_POOL / N_IN;                  // every input has its own quarter of the pool
   localparam int unsigned N_FAR      = N_CHOICE - AT_POOL - N_OWN;     // and a few signals of the quarter two places away
   localparam int unsigned AT_FAR     = AT_POOL + N_OWN;
   localparam int unsigned FAR_STEP   = 2;

   // Outputs. Output j can take element e if bit (e - j) mod N_LUT of TAPS is 1
   localparam logic [N_LUT-1:0] TAPS  = 16'b0001_0110_0010_1011;
   localparam int unsigned OUT_SEL_W  = 3;
   localparam int unsigned OUT_CFG_W  = 4;                              // bits of a word for each output
   localparam int unsigned OUT_PER_W  = 4;                              // outputs in each word

   // Controls: count and clear of the counter, clock enable of the elements
   localparam int unsigned N_CTL      = 3;
   localparam int unsigned CTL_COUNT  = 0;
   localparam int unsigned CTL_CLEAR  = 1;
   localparam int unsigned CTL_CE     = 2;
   localparam int unsigned CTL_CFG_W  = SEL_W + 1;                      // selector and inversion
   localparam int unsigned N_CTL_ELEM = 11;                             // elements that a control can take

   localparam int unsigned CNT_CFG_W  = CNT_W + 2;                      // LIMIT, SAT, CLRCNT

   // Configuration words
   localparam int unsigned WORD_COMB  = 2 * N_LUT;                      // before it, two words per element
   localparam int unsigned WORD_CE    = WORD_COMB + 1;
   localparam int unsigned WORD_OUT   = WORD_CE + 1;
   localparam int unsigned WORD_CNT   = WORD_OUT + N_OUT / OUT_PER_W;   // shared with the last output
   localparam int unsigned WORD_CTL   = WORD_CNT + 1;

   // Place of element e in the selector of output j: after the constant 0 and after the elements before it that j can take
   function automatic int unsigned out_place(input int unsigned j, input int unsigned e);
      out_place = 1;
      for (int unsigned k = 0; k < e; k++) begin
         if (TAPS[(k + N_LUT - j) % N_LUT]) begin
            out_place = out_place + 1;
         end
      end
   endfunction

   logic [1:0]                pin_q;               // pins 0 and 1 one clock later. Also while en_i is 0: no false edge at the start
   logic [N_LUT-1:0]          elem_q, elem_next, lut, elem_take;
   logic [N_FIRST-1:0]        y_first, y_second;   // LUT or flip-flop. Two vectors, because the second depends on the first
   logic [N_LUT-1:0]          elem_y;
   logic [N_LUT-1:0]          cfg_comb, cfg_ce;
   logic [N_IN-1:0][N_IN-1:0] group;
   logic [N_POOL-1:0]         pool_first, pool_second;
   logic [N_CTL-1:0]          ctl;
   logic [N_OUT-1:0]          out_sel;

   logic [CNT_CFG_W-1:0]      cfg_cnt;
   logic [CNT_W-1:0]          cnt_q, cnt_next, limit;
   logic                      cnt_end, saturate, clear_if_count, count, clear;

   // ---- signals that the elements see

   assign group[0]    = {pin_q, in_i.pin[1:0]};
   assign group[1]    = {in_i.tx_act, in_i.tx_half, in_i.tx_end, in_i.tx_bit};
   assign group[2]    = {in_i.tag[1:0], in_i.rx_end, in_i.rx_mid};
   assign group[3]    = {in_i.tag[3:2], in_i.pin[3:2]};

   // Only the second level and the controls see a LUT of the first level without its flip-flop, so there can be no loop.
   assign pool_first  = {elem_q, in_i.rx_last, in_i.rx_hunt, in_i.crc_msb, cnt_end, cnt_q};
   assign pool_second = {elem_q[N_LUT-1:N_FIRST], y_first, in_i.rx_last, in_i.rx_hunt, in_i.crc_msb, cnt_end, cnt_q};

   // ---- elements

   cfg_word #(
      .W(N_LUT)
   ) u_cfg_comb (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(cfg_we_i[WORD_COMB]),
      .data_i(cfg_data_i),
      .word_o(cfg_comb)
   );

   cfg_word #(
      .W(N_LUT)
   ) u_cfg_ce (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(cfg_we_i[WORD_CE]),
      .data_i(cfg_data_i),
      .word_o(cfg_ce)
   );

   for (genvar e = 0; e < N_LUT; e++) begin : g_elem
      localparam int unsigned TURN = e / N_IN;     // turns the groups, so that not all the elements can take the same pairs

      logic [N_CHOICE-1:0]   truth;
      logic [N_IN*SEL_W-1:0] sel;
      logic [N_IN-1:0]       addr;
      logic [N_POOL-1:0]     pool;

      cfg_word #(
         .W(N_CHOICE)
      ) u_cfg_truth (
         .clk(clk),
         .rst_n(rst_n),
         .we_i(cfg_we_i[2*e]),
         .data_i(cfg_data_i),
         .word_o(truth)
      );

      cfg_word #(
         .W(N_IN*SEL_W)
      ) u_cfg_sel (
         .clk(clk),
         .rst_n(rst_n),
         .we_i(cfg_we_i[2*e + 1]),
         .data_i(cfg_data_i),
         .word_o(sel)
      );

      if (e < N_FIRST) begin : g_first
         assign pool       = pool_first;
         assign y_first[e] = cfg_comb[e] ? lut[e] : elem_q[e];
      end else begin : g_second
         assign pool                  = pool_second;
         assign y_second[e - N_FIRST] = cfg_comb[e] ? lut[e] : elem_q[e];
      end

      for (genvar i = 0; i < N_IN; i++) begin : g_in
         localparam int unsigned OWN = (i + N_LUT - e) % N_IN;               // first signal of its quarter of the pool
         localparam int unsigned FAR = (i + FAR_STEP + N_LUT - e) % N_IN;

         logic [N_CHOICE-1:0] choice;

         for (genvar h = 0; h < N_IN; h++) begin : g_group
            localparam int unsigned A = (i + N_CHOICE - h * TURN) % N_IN;
            localparam int unsigned B = (i + N_CHOICE - 1 - h * TURN) % N_IN;

            assign choice[N_PAIR*h]     = group[h][(A < B) ? A : B];
            assign choice[N_PAIR*h + 1] = group[h][(A < B) ? B : A];
         end

         for (genvar m = 0; m < N_OWN; m++) begin : g_own
            assign choice[AT_POOL + m] = pool[OWN + N_IN * m];
         end

         for (genvar m = 0; m < N_FAR; m++) begin : g_far
            assign choice[AT_FAR + m] = pool[FAR + N_IN * ((TURN * N_FAR + m) % N_OWN)];
         end

         assign addr[i] = choice[sel[SEL_W*i +: SEL_W]];
      end

      assign lut[e] = truth[addr];
   end

   assign elem_y    = {y_second, y_first};
   assign elem_take = ~cfg_ce | {N_LUT{ctl[CTL_CE]}};
   assign elem_next = en_i ? ((lut & elem_take) | (elem_q & ~elem_take)) : '0;

   // ---- outputs

   for (genvar j = 0; j < N_OUT; j++) begin : g_out
      localparam int unsigned N_DIRECT = (j == OUT_RX_BIT) ? 2 : 0;          // pins that this output can take directly
      localparam int unsigned THIS_W   = OUT_SEL_W + ((j <= OUT_RX_BIT) ? 1 : 0);
      localparam int unsigned AT       = OUT_CFG_W * (j % OUT_PER_W);

      logic [THIS_W-1:0]   cfg_out, cfg_out_data;
      logic [N_CHOICE-1:0] choice;                 // what no rule names is 0

      assign cfg_out_data = cfg_data_i[AT +: THIS_W];

      cfg_word #(
         .W(THIS_W)
      ) u_cfg_out (
         .clk(clk),
         .rst_n(rst_n),
         .we_i(cfg_we_i[WORD_OUT + j / OUT_PER_W]),
         .data_i(cfg_out_data),
         .word_o(cfg_out)
      );

      assign choice[0] = 1'b0;

      for (genvar e = 0; e < N_LUT; e++) begin : g_tap
         if (TAPS[(e + N_LUT - j) % N_LUT]) begin : g_yes
            assign choice[out_place(j, e)] = elem_y[e];
         end
      end

      if (N_DIRECT != 0) begin : g_direct
         assign choice[N_CHOICE-1:(1<<OUT_SEL_W)] = {{(N_CHOICE - (1<<OUT_SEL_W) - N_DIRECT){1'b0}}, pin_q};
         assign out_sel[j]                        = choice[cfg_out];
      end else if (j < N_LINE) begin : g_line
         assign choice[N_CHOICE-1:(1<<OUT_SEL_W)] = '0;
         assign out_sel[j]                        = choice[{1'b0, cfg_out[OUT_SEL_W-1:0]}] ^ cfg_out[OUT_SEL_W];
      end else begin : g_plain
         assign choice[N_CHOICE-1:(1<<OUT_SEL_W)] = '0;
         assign out_sel[j]                        = choice[{1'b0, cfg_out}];
      end
   end

   assign out_o = en_i ? out_sel : '0;

   // ---- controls

   for (genvar k = 0; k < N_CTL; k++) begin : g_ctl
      logic [CTL_CFG_W-1:0]  cfg_ctl, cfg_ctl_data;
      logic [N_CHOICE-1:0]   choice;
      logic [N_CTL_ELEM-1:0] ctl_elem;

      assign cfg_ctl_data = cfg_data_i[CTL_CFG_W*k +: CTL_CFG_W];
      assign ctl_elem     = {elem_q[N_CTL_ELEM-1:N_FIRST], y_first};

      cfg_word #(
         .W(CTL_CFG_W)
      ) u_cfg_ctl (
         .clk(clk),
         .rst_n(rst_n),
         .we_i(cfg_we_i[WORD_CTL]),
         .data_i(cfg_ctl_data),
         .word_o(cfg_ctl)
      );

      if (k == CTL_CLEAR) begin : g_clear
         assign choice = {ctl_elem, pin_q[0], in_i.tx_act, in_i.tx_bit, in_i.pin[0], 1'b0};
      end else begin : g_pace
         assign choice = {ctl_elem, in_i.rx_end, in_i.rx_mid, in_i.tx_act, in_i.tx_end, 1'b0};
      end

      assign ctl[k] = choice[cfg_ctl[SEL_W-1:0]] ^ cfg_ctl[SEL_W];
   end

   // ---- counter

   logic [CNT_CFG_W-1:0] cfg_cnt_data;

   assign cfg_cnt_data = cfg_data_i[OUT_CFG_W +: CNT_CFG_W];

   cfg_word #(
      .W(CNT_CFG_W)
   ) u_cfg_cnt (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(cfg_we_i[WORD_CNT]),
      .data_i(cfg_cnt_data),
      .word_o(cfg_cnt)
   );

   assign limit          = cfg_cnt[CNT_W-1:0];
   assign saturate       = cfg_cnt[CNT_W];
   assign clear_if_count = cfg_cnt[CNT_W+1];       // clear acts only in a clock that counts
   assign cnt_end        = (cnt_q == limit);
   assign count          = ctl[CTL_COUNT];
   assign clear          = ctl[CTL_CLEAR];

   always_comb begin : p_cnt
      cnt_next = cnt_q;
      if (!en_i || (clear && (count || !clear_if_count))) begin
         cnt_next = '0;
      end else if (count && !cnt_end) begin
         cnt_next = cnt_q + CNT_W'(1);
      end else if (count && !saturate) begin
         cnt_next = '0;
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         pin_q  <= '0;
         elem_q <= '0;
         cnt_q  <= '0;
      end else begin
         pin_q  <= in_i.pin[1:0];
         elem_q <= elem_next;
         cnt_q  <= cnt_next;
      end
   end

endmodule
