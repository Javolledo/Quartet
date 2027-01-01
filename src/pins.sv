// ----------------------------------------------------------------------------
// Module    : pins
// Purpose   : pin matrix: decides in every clock the level and the enable of each output (spec, section 11).
// Interface : for each cluster, one action of the thread that executes and up to four timed ones. cfg_we_i writes the
//             configuration word of one output. deny_*_o say, in the same clock, that a pin did not belong to the
//             thread.
// Latency   : an action of clock c is on the output at the end of clock c.
// ----------------------------------------------------------------------------
module pins #(
   parameter int unsigned N_CLUSTER = 1
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [1:0]                thread_i,     // thread that executes, the same in every cluster
   input  logic [N_CLUSTER-1:0][3:0][1:0] thread_group_i,
   // action of the thread that executes, one bit per pin. Pins 14 and 15 do not exist
   input  logic [N_CLUSTER-1:0][15:0] now_mask_i,
   input  logic [N_CLUSTER-1:0][15:0] now_level_i,
   input  logic [N_CLUSTER-1:0][15:0] now_enable_i,
   output logic [N_CLUSTER-1:0]      deny_now_o,
   // timed actions, one per thread
   input  logic [N_CLUSTER-1:0][3:0] timed_fire_i,
   input  logic [N_CLUSTER-1:0][3:0][3:0] timed_pin_i,
   input  logic [N_CLUSTER-1:0][3:0] timed_level_i,
   input  logic [N_CLUSTER-1:0][3:0] timed_enable_i,
   output logic [N_CLUSTER-1:0][3:0] deny_timed_o,
   // lines of the line units: bit 4u + k is line k of line unit u
   input  logic [N_CLUSTER-1:0][7:0] line_i,
   input  logic [N_CLUSTER-1:0][1:0][1:0] lu_group_i,
   // configuration. Address and data keep their value in the two clocks after cfg_we_i
   input  logic                      cfg_we_i,
   input  logic [3:0]                cfg_addr_i,
   input  logic [15:0]               cfg_data_i,
   output logic [quartet_pkg::N_OUT-1:0] level_o,
   output logic [quartet_pkg::N_OUT-1:0] enable_o
);

   localparam int unsigned N_OUT     = quartet_pkg::N_OUT;
   localparam int unsigned N_TH      = quartet_pkg::N_THREAD;
   localparam int unsigned CFG_W     = quartet_pkg::PIN_LEVEL; // bits 9:0 of PINn (pin_cfg_t)
   localparam logic [3:0]  PIN_LIMIT = 4'(N_OUT);              // pins 14 and 15 do not exist

   // Registered write strobes for cfg_word latches: asserted in clock c + 1 while cfg_data_i is still stable.
   logic [N_OUT-1:0]       cfg_we_q;
   logic [N_OUT-1:0]       cfg_we_next;
   logic [CFG_W-1:0]       cfg_wdata;
   logic                   cfg_lvl_w;
   logic                   cfg_en_w;
   logic                   cfg_drain_w;      // the mode that is being written is open drain

   // Configuration fields stored in cfg_word, kept as separate packed arrays (L-09).
   logic [N_OUT-1:0][1:0]  cfg_group;
   logic [N_OUT-1:0]       cfg_cluster;
   logic [N_OUT-1:0]       cfg_source;
   logic [N_OUT-1:0][2:0]  cfg_line;
   logic [N_OUT-1:0][1:0]  cfg_mode;
   logic [N_OUT-1:0]       cfg_invert;

   // Resolved per-cluster actions per pin (mutually exclusive across clusters because each pin has one cfg_cluster).
   logic [N_CLUSTER-1:0][N_OUT-1:0] now_ok, now_lvl_g, now_en_g;
   logic [N_CLUSTER-1:0][N_OUT-1:0] timed_hit, timed_lvl_g, timed_en_g;

   // Output registers: every pin level and enable comes straight from a flip-flop (S-05).
   logic [N_OUT-1:0]       level_q, level_next;
   logic [N_OUT-1:0]       enable_q, enable_next;

   assign cfg_wdata = cfg_data_i[CFG_W-1:0];
   assign cfg_lvl_w = cfg_data_i[quartet_pkg::PIN_LEVEL];
   assign cfg_drain_w = (cfg_data_i[quartet_pkg::PIN_MODE +: 2] == quartet_pkg::EN_DRAIN);
   assign cfg_en_w  = cfg_drain_w ? !cfg_lvl_w : cfg_data_i[quartet_pkg::PIN_ENABLE];
   assign level_o   = level_q;
   assign enable_o  = enable_q;

   // One cfg_word per output pin and one-hot write decode shared by cfg_we_q and direct level/enable load.
   for (genvar p = 0; p < N_OUT; p++) begin : g_cfg
      localparam logic [3:0] P_NUM = 4'(p);

      logic [CFG_W-1:0]      raw_cfg;
      quartet_pkg::pin_cfg_t pin_cfg;

      assign cfg_we_next[p] = cfg_we_i && (cfg_addr_i == P_NUM);

      cfg_word #(
         .W(CFG_W)
      ) u_cfg (
         .clk(clk),
         .rst_n(rst_n),
         .we_i(cfg_we_q[p]),
         .data_i(cfg_wdata),
         .word_o(raw_cfg)
      );

      assign pin_cfg        = raw_cfg;
      assign cfg_group[p]   = pin_cfg.group;
      assign cfg_cluster[p] = pin_cfg.cluster;
      assign cfg_source[p]  = pin_cfg.source;
      assign cfg_line[p]    = pin_cfg.line;
      assign cfg_mode[p]    = pin_cfg.mode;
      assign cfg_invert[p]  = pin_cfg.invert;
   end

   // Permission checks and timed-action priority per cluster.
   // Resolving thread priority once per cluster (6 comparators) makes timed hits one-hot per pin and removes all
   // per-pin priority muxes and per-pin cluster muxes on timed level/enable.
   for (genvar c = 0; c < N_CLUSTER; c++) begin : g_cluster
      localparam logic C_BIT = c[0];

      logic [1:0]       c_grp0, c_grp1, c_grp2, c_grp3;
      logic [1:0]       now_group;
      logic [15:0]      c_now_mask, c_now_lvl, c_now_en;
      logic             unused_now;
      logic [N_OUT-1:0] now_allow;
      logic [N_OUT-1:0] now_denied;
      logic [3:0]       c_t_pin0, c_t_pin1, c_t_pin2, c_t_pin3;
      logic [3:0]       c_t_lvl, c_t_en;
      logic [N_TH-1:0]  t_ok;
      logic [N_TH-1:0]  t_win;
      logic [N_OUT-1:0] c_t0_hit, c_t1_hit, c_t2_hit, c_t3_hit;

      assign c_grp0     = thread_group_i[c][0];
      assign c_grp1     = thread_group_i[c][1];
      assign c_grp2     = thread_group_i[c][2];
      assign c_grp3     = thread_group_i[c][3];
      assign c_now_mask = now_mask_i[c];
      assign c_now_lvl  = now_level_i[c];
      assign c_now_en   = now_enable_i[c];
      assign unused_now = &{c_now_lvl[15:N_OUT], c_now_en[15:N_OUT], 1'b0};  // pins that do not exist
      assign c_t_pin0   = timed_pin_i[c][0];
      assign c_t_pin1   = timed_pin_i[c][1];
      assign c_t_pin2   = timed_pin_i[c][2];
      assign c_t_pin3   = timed_pin_i[c][3];
      assign c_t_lvl    = timed_level_i[c];
      assign c_t_en     = timed_enable_i[c];

      always_comb begin : p_now_grp
         case (thread_i)
            2'd0:    now_group = c_grp0;
            2'd1:    now_group = c_grp1;
            2'd2:    now_group = c_grp2;                // waive L-08: number of the thread
            default: now_group = c_grp3;
         endcase
      end

      for (genvar p = 0; p < N_OUT; p++) begin : g_now_pin
         logic       c_match;
         logic [1:0] p_grp;

         assign c_match        = (cfg_cluster[p] == C_BIT);
         assign p_grp          = cfg_group[p];
         assign now_allow[p]   = c_match && (p_grp == now_group);
         assign now_ok[c][p]   = c_now_mask[p] && now_allow[p];
         assign now_denied[p]  = c_now_mask[p] && !now_allow[p];
         assign now_lvl_g[c][p] = now_ok[c][p] && c_now_lvl[p];
         assign now_en_g[c][p]  = now_ok[c][p] && c_now_en[p];
      end

      assign deny_now_o[c] = (|now_denied) || (|c_now_mask[15:N_OUT]);

      for (genvar t = 0; t < N_TH; t++) begin : g_timed_perm
         logic       t_fire;
         logic [3:0] t_pin;
         logic [1:0] t_grp;
         logic       t_exists;
         logic [3:0] t_idx;
         logic       t_allowed;

         assign t_fire    = timed_fire_i[c][t];
         assign t_pin     = timed_pin_i[c][t];
         assign t_grp     = thread_group_i[c][t];
         assign t_exists  = (t_pin < PIN_LIMIT);
         assign t_idx     = t_exists ? t_pin : 4'd0;
         assign t_allowed = t_exists && (cfg_cluster[t_idx] == C_BIT) && (cfg_group[t_idx] == t_grp);
         assign t_ok[t]   = t_fire && t_allowed;

         assign deny_timed_o[c][t] = t_fire && !t_allowed;
      end

      // Lower thread number wins if two allowed timed actions target the same pin.
      assign t_win[0] = t_ok[0];
      assign t_win[1] = t_ok[1] && !(t_ok[0] && (c_t_pin0 == c_t_pin1));
      assign t_win[2] = t_ok[2] && !(t_ok[0] && (c_t_pin0 == c_t_pin2))
                                && !(t_ok[1] && (c_t_pin1 == c_t_pin2));
      assign t_win[3] = t_ok[3] && !(t_ok[0] && (c_t_pin0 == c_t_pin3))
                                && !(t_ok[1] && (c_t_pin1 == c_t_pin3))
                                && !(t_ok[2] && (c_t_pin2 == c_t_pin3));

      for (genvar t = 0; t < N_TH; t++) begin : g_timed_dec
         logic [3:0]       t_pin;
         logic             w_en;
         logic [3:0]       lo_oh;
         logic [3:0]       hi_ok;
         logic [N_OUT-1:0] pin_hit;

         assign t_pin = timed_pin_i[c][t];
         assign w_en  = t_win[t];

         assign lo_oh = {
             t_pin[1] &&  t_pin[0],
             t_pin[1] && !t_pin[0],
            !t_pin[1] &&  t_pin[0],
            !t_pin[1] && !t_pin[0]
         };
         assign hi_ok = {
            w_en &&  t_pin[3] &&  t_pin[2],
            w_en &&  t_pin[3] && !t_pin[2],
            w_en && !t_pin[3] &&  t_pin[2],
            w_en && !t_pin[3] && !t_pin[2]
         };

         for (genvar p = 0; p < N_OUT; p++) begin : g_dec
            localparam int unsigned HI = p / 4;
            localparam int unsigned LO = p % 4;
            assign pin_hit[p] = hi_ok[HI] && lo_oh[LO];
         end

         if (t == 0) begin : g_t0
            assign c_t0_hit = pin_hit;
         end else if (t == 1) begin : g_t1
            assign c_t1_hit = pin_hit;
         end else if (t == 2) begin : g_t2
            assign c_t2_hit = pin_hit;
         end else begin : g_t3
            assign c_t3_hit = pin_hit;
         end
      end

      // Because c_t0_hit..c_t3_hit are mutually exclusive per pin, OR reduces all four threads cleanly.
      for (genvar p = 0; p < N_OUT; p++) begin : g_timed_or
         assign timed_hit[c][p]   = c_t0_hit[p] || c_t1_hit[p] || c_t2_hit[p] || c_t3_hit[p];
         assign timed_lvl_g[c][p] = (c_t0_hit[p] && c_t_lvl[0]) || (c_t1_hit[p] && c_t_lvl[1]) ||
                                    (c_t2_hit[p] && c_t_lvl[2]) || (c_t3_hit[p] && c_t_lvl[3]);
         assign timed_en_g[c][p]  = (c_t0_hit[p] && c_t_en[0])  || (c_t1_hit[p] && c_t_en[1])  ||
                                    (c_t2_hit[p] && c_t_en[2])  || (c_t3_hit[p] && c_t_en[3]);
      end
   end

   // Per-pin action merge, shared line-pair selection, and next level/enable logic.
   for (genvar p = 0; p < N_OUT; p++) begin : g_pin
      logic [1:0] p_group;
      logic       p_cluster;
      logic       p_source;
      logic [2:0] p_line;
      logic [1:0] p_mode;
      logic       p_invert;
      logic       p_we;
      logic       p_lvl_q;
      logic       p_en_q;
      logic       c_valid;
      logic       p_now_hit;
      logic       p_now_lvl;
      logic       p_now_en;
      logic       p_t_hit;
      logic       p_t_lvl;
      logic       p_t_en;
      logic [1:0] p_lu_group;
      logic [1:0] line_pair;
      logic       line_ok;
      logic       line_val;
      logic       nbr_val;
      logic       act_hit;
      logic       act_lvl;
      logic       act_en;
      logic       p_lvl_kept;
      logic       p_lvl_next;
      logic       p_en_next;
      logic       p_drain;

      assign p_group   = cfg_group[p];
      assign p_cluster = cfg_cluster[p];
      assign p_source  = cfg_source[p];
      assign p_line    = cfg_line[p];
      assign p_mode    = cfg_mode[p];
      assign p_invert  = cfg_invert[p];
      assign p_we      = cfg_we_next[p];
      assign p_lvl_q   = level_q[p];
      assign p_en_q    = enable_q[p];

      if (N_CLUSTER == 2) begin : g_two
         logic [1:0] c0_lu0_g, c0_lu1_g, c1_lu0_g, c1_lu1_g;
         logic [7:0] c0_lines, c1_lines;
         logic [1:0] c0_pair, c1_pair;

         assign c0_lu0_g = lu_group_i[0][0];
         assign c0_lu1_g = lu_group_i[0][1];
         assign c1_lu0_g = lu_group_i[1][0];
         assign c1_lu1_g = lu_group_i[1][1];
         assign c0_lines = line_i[0];
         assign c1_lines = line_i[1];

         assign c0_pair = p_line[2] ? (p_line[1] ? c0_lines[7:6] : c0_lines[5:4])
                                    : (p_line[1] ? c0_lines[3:2] : c0_lines[1:0]);
         assign c1_pair = p_line[2] ? (p_line[1] ? c1_lines[7:6] : c1_lines[5:4])
                                    : (p_line[1] ? c1_lines[3:2] : c1_lines[1:0]);

         // Cluster 0 and cluster 1 hits are mutually exclusive per pin, so OR replaces cluster muxes.
         assign c_valid    = 1'b1;
         assign p_now_hit  = now_ok[0][p]      || now_ok[1][p];
         assign p_now_lvl  = now_lvl_g[0][p]   || now_lvl_g[1][p];
         assign p_now_en   = now_en_g[0][p]    || now_en_g[1][p];
         assign p_t_hit    = timed_hit[0][p]   || timed_hit[1][p];
         assign p_t_lvl    = timed_lvl_g[0][p] || timed_lvl_g[1][p];
         assign p_t_en     = timed_en_g[0][p]  || timed_en_g[1][p];
         assign p_lu_group = p_cluster ? (p_line[2] ? c1_lu1_g : c1_lu0_g) : (p_line[2] ? c0_lu1_g : c0_lu0_g);
         assign line_pair  = p_cluster ? c1_pair : c0_pair;
      end else begin : g_one
         logic [1:0] c0_lu0_g, c0_lu1_g;
         logic [7:0] c0_lines;

         assign c0_lu0_g = lu_group_i[0][0];
         assign c0_lu1_g = lu_group_i[0][1];
         assign c0_lines = line_i[0];

         // With one cluster, p_cluster == 1 asks for a cluster that does not exist and belongs to nobody.
         assign c_valid    = !p_cluster;
         assign p_now_hit  = now_ok[0][p];
         assign p_now_lvl  = now_lvl_g[0][p];
         assign p_now_en   = now_en_g[0][p];
         assign p_t_hit    = timed_hit[0][p];
         assign p_t_lvl    = timed_lvl_g[0][p];
         assign p_t_en     = timed_en_g[0][p];
         assign p_lu_group = p_line[2] ? c0_lu1_g : c0_lu0_g;
         assign line_pair  = p_line[2] ? (p_line[1] ? c0_lines[7:6] : c0_lines[5:4])
                                       : (p_line[1] ? c0_lines[3:2] : c0_lines[1:0]);
      end

      // Share one 2-bit line pair between the data line and its neighbour (line XOR 1).
      assign line_ok  = c_valid && (p_lu_group == p_group);
      assign line_val = line_ok ? (p_line[0] ? line_pair[1] : line_pair[0]) : 1'b0;
      assign nbr_val  = line_ok ? (p_line[0] ? line_pair[0] : line_pair[1]) : 1'b0;

      // Executing thread wins over any timed action on the same pin.
      assign act_hit = p_now_hit || p_t_hit;
      assign act_lvl = p_now_hit ? p_now_lvl : p_t_lvl;
      assign act_en  = p_now_hit ? p_now_en  : (p_t_hit ? p_t_en : p_en_q);

      always_comb begin : p_pin_next
         // A write to PINn loads level and enable directly at the end of clock c; other fields apply from c + 1.
         if (p_we) begin
            p_lvl_next = cfg_lvl_w;
            p_en_next  = cfg_en_w;
         end else begin
            if (p_source) begin
               p_lvl_next = p_invert ^ line_val;
            end else if (act_hit) begin
               p_lvl_next = p_invert ^ act_lvl;
            end else begin
               p_lvl_next = p_lvl_kept;
            end

            case (p_mode)
               quartet_pkg::EN_THREAD: begin
                  p_en_next = act_en;
               end
               quartet_pkg::EN_ALWAYS: begin
                  p_en_next = 1'b1;
               end
               quartet_pkg::EN_LINE: begin
                  p_en_next = nbr_val;
               end
               quartet_pkg::EN_DRAIN: begin
                  p_en_next = !p_lvl_next;
               end
               default: begin
                  p_en_next = 1'b0;
               end
            endcase
         end
      end

      // Open drain: the pad gets a 0 and only the enable moves. If both moved, the skew between the two could drive a 1
      // for an instant. The enable is then the only copy of the level.
      if (p < quartet_pkg::N_UIO) begin : g_drain
         assign p_drain    = p_we ? cfg_drain_w : (p_mode == quartet_pkg::EN_DRAIN);
         assign p_lvl_kept = (p_mode == quartet_pkg::EN_DRAIN) ? !p_en_q : p_lvl_q;
      end else begin : g_always_driven
         assign p_drain    = 1'b0;
         assign p_lvl_kept = p_lvl_q;
      end

      assign level_next[p]  = p_lvl_next && !p_drain;
      assign enable_next[p] = p_en_next;
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         cfg_we_q <= '0;
         level_q  <= '0;
         enable_q <= '0;
      end else begin
         cfg_we_q <= cfg_we_next;
         level_q  <= level_next;
         enable_q <= enable_next;
      end
   end

endmodule
