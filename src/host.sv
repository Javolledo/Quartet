// ----------------------------------------------------------------------------
// Module    : host
// Purpose   : host port: SPI target that turns each word into one access to a cluster or to the registers of the chip
//             (spec, sections 7 and 12).
// Interface : req_o stays the same until gnt_i, or until a new command cancels it. Address and data of a request, and
//             of a write to the pin matrix, keep their value in the two clocks after they are served. The answer of a
//             read comes one clock after gnt_i.
// Latency   : miso_o changes at most four clocks after the rising edge of the SPI clock at the pin.
// ----------------------------------------------------------------------------
module host #(
   parameter int unsigned N_CLUSTER = 1,
   parameter int unsigned N_LUT     = 16
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      cs_n_i,       // the three inputs come from the synchronisers
   input  logic                      sck_i,
   input  logic                      mosi_i,
   output logic                      miso_o,
   output logic                      irq_o,
   // access to the clusters
   output quartet_pkg::bus_req_t     req_o,
   output logic [N_CLUSTER-1:0]      req_sel_o,    // cluster of the request, one hot
   input  logic [N_CLUSTER-1:0]      gnt_i,
   input  logic [N_CLUSTER-1:0][15:0] rdata_i,
   input  logic [N_CLUSTER-1:0]      irq_i,
   input  logic [N_CLUSTER-1:0]      irq_err_en_i, // IRQEN[8] of each cluster, for the errors of the host port itself
   // pin matrix
   output logic                      pin_we_o,
   output logic [3:0]                pin_addr_o,
   output logic [15:0]               pin_data_o
);

   localparam int unsigned WORD_W     = quartet_pkg::WORD_W;
   localparam int unsigned ADDR_W     = quartet_pkg::ADDR_W;
   localparam int unsigned CLUSTER_W  = quartet_pkg::CLUSTER_W;
   localparam int unsigned SHIFT_W    = WORD_W - 1;            // bit 15 lives in miso_q on TX, bit 0 is mosi_i on RX
   localparam logic [3:0]  LAST_BIT   = 4'd15;
   localparam logic [3:0]  PIN_LIMIT  = 4'(quartet_pkg::N_OUT);
   localparam logic [CLUSTER_W-1:0] CLUSTER_LIMIT = CLUSTER_W'(N_CLUSTER);
   localparam logic [WORD_W-1:0]    SIZE_VALUE    = {4'd0, 8'(N_LUT), 4'(N_CLUSTER)};

   typedef enum logic [0:0] {ST_CMD, ST_DATA} state_t;

   // SPI framing and decoded command state.
   state_t                state_q, state_next;
   logic                  sck_q;                               // previous sampled sck_i for rising-edge detection
   logic [3:0]            cnt_bit_q, cnt_bit_next;
   logic                  cmd_write_q, cmd_write_next;         // also drives req_o.write (a new command cancels req)
   logic                  cmd_cluster_q, cmd_cluster_next;     // target is an existing cluster
   logic                  cmd_chip_q, cmd_chip_next;           // target is cluster CHIP (7)
   logic [ADDR_W-1:0]     addr_q, addr_next;

   // Shared RX/TX shift register: RX only runs during command/write, TX only runs during read.
   logic [SHIFT_W-1:0]    shift_q, shift_next;
   logic                  miso_q, miso_next;
   logic                  irq_q, irq_next;

   // Pending cluster request and 2-clock hold after a served request or pin write (for cfg_word latches).
   logic                  req_valid_q, req_valid_next;
   logic [ADDR_W-1:0]     req_addr_q, req_addr_next;
   logic [WORD_W-1:0]     req_data_q, req_data_next;
   logic                  hold_q, hold_next;                   // 1 in the first clock after gnt_i or pin_we_o
   logic                  launch_q, launch_next;               // waits for hold_q to clear before launching request
   logic                  launch_lsb_q, launch_lsb_next;       // bit 0 of a delayed write word

   // Read tracking: stale_q marks a read whose SPI word deadline has already passed (reused for req and resp).
   logic [WORD_W-1:0]     rdata_q, rdata_next;                 // last word read (re-sent if a read arrives late)
   logic                  read_ready_q, read_ready_next;       // rdata_q holds the word for the current read slot
   logic                  resp_wait_q, resp_wait_next;         // cluster rdata_i arrives in this clock
   logic                  stale_q, stale_next;

   // Chip registers and local write strobe (serves PINn / SUM / HERR one clock after word end via req_data_q).
   logic [WORD_W-1:0]     sum_q, sum_next;
   logic                  herr_q, herr_next;
   logic                  local_we_q, local_we_next;

   // Plain wires for bit-slices (keeps always_comb free of constant selects for Icarus).
   logic                  sck_rise;
   logic [WORD_W-1:0]     word_in;
   logic                  cmd_in_write;
   logic [CLUSTER_W-1:0]  cmd_in_cluster;
   logic                  cmd_in_sel;
   logic [ADDR_W-1:0]     cmd_in_addr;
   logic                  req_data_lsb;
   logic                  req_is_pin_addr;
   logic                  pin_we;
   logic                  gnt_hit;
   logic                  req_locked;
   logic [WORD_W-1:0]     rdata_sel;
   logic [WORD_W-1:0]     local_rdata;
   logic [WORD_W-1:0]     data_now;
   logic                  data_now_msb;
   logic [SHIFT_W-1:0]    data_now_lo;
   logic                  shift_msb;
   logic [SHIFT_W-2:0]    shift_lo;
   logic                  data_ok;
   logic                  addr_hi_zero;
   logic [1:0]            addr_lo;
   logic                  cmd_sel_cur, cmd_sel_next;
   logic                  req_sel_cur, req_sel_next;

   assign sck_rise        = !cs_n_i && sck_i && !sck_q;
   assign word_in         = {shift_q, mosi_i};
   assign cmd_in_write    = word_in[WORD_W-1];
   assign cmd_in_cluster  = word_in[ADDR_W +: CLUSTER_W];
   assign cmd_in_sel      = cmd_in_cluster[0];
   assign cmd_in_addr     = word_in[ADDR_W-1:0];
   assign req_data_lsb    = req_data_q[0];
   assign req_is_pin_addr = (req_addr_q[ADDR_W-1:4] == quartet_pkg::CHIP_PIN0[ADDR_W-1:4]) &&
                            (req_addr_q[3:0] < PIN_LIMIT);
   assign pin_we          = local_we_q && cmd_chip_q && req_is_pin_addr;
   assign req_locked      = gnt_hit || hold_q || pin_we;
   assign data_now        = resp_wait_q ? rdata_sel : rdata_q;
   assign data_now_msb    = data_now[WORD_W-1];
   assign data_now_lo     = data_now[SHIFT_W-1:0];
   assign shift_msb       = shift_q[SHIFT_W-1];
   assign shift_lo        = shift_q[SHIFT_W-2:0];
   assign data_ok         = read_ready_q || (resp_wait_q && !stale_q);
   assign addr_hi_zero    = (addr_q[ADDR_W-1:2] == '0);
   assign addr_lo         = addr_q[1:0];

   // Cluster select registers are only instantiated when there are two clusters (S-07).
   if (N_CLUSTER == 2) begin : g_two
      logic cmd_sel_q;
      logic req_sel_q;

      always_ff @(posedge clk or negedge rst_n) begin : p_sel_reg
         if (!rst_n) begin
            cmd_sel_q <= 1'b0;
            req_sel_q <= 1'b0;
         end else begin
            cmd_sel_q <= cmd_sel_next;
            req_sel_q <= req_sel_next;
         end
      end

      assign cmd_sel_cur = cmd_sel_q;
      assign req_sel_cur = req_sel_q;
      assign req_sel_o   = {req_valid_q && req_sel_q, req_valid_q && !req_sel_q};
      assign gnt_hit     = req_valid_q && (req_sel_q ? gnt_i[1] : gnt_i[0]);
      assign rdata_sel   = req_sel_q ? rdata_i[1] : rdata_i[0];
   end else begin : g_one
      logic unused_sel;

      assign unused_sel  = &{cmd_sel_next, req_sel_next, 1'b0};
      assign cmd_sel_cur = 1'b0;
      assign req_sel_cur = 1'b0;
      assign req_sel_o   = {req_valid_q};
      assign gnt_hit     = req_valid_q && gnt_i[0];
      assign rdata_sel   = rdata_i[0];
   end

   // Local read mux for chip registers (0x000..0x003) and non-existent clusters.
   always_comb begin : p_local_rdata
      local_rdata = '0;
      if (cmd_chip_q && addr_hi_zero) begin
         case (addr_lo)
            quartet_pkg::CHIP_ID[1:0]: begin
               local_rdata = quartet_pkg::ID_VALUE;
            end
            quartet_pkg::CHIP_SIZE[1:0]: begin
               local_rdata = SIZE_VALUE;
            end
            quartet_pkg::CHIP_SUM[1:0]: begin
               local_rdata = sum_q;
            end
            quartet_pkg::CHIP_HERR[1:0]: begin
               local_rdata = {{(WORD_W-1){1'b0}}, herr_q};
            end
            default: begin
               local_rdata = '0;
            end
         endcase
      end
   end

   // Control path: SPI framing, request lifecycle, error flags and address counter.
   logic do_cmd_load;
   logic do_addr_inc;
   logic do_local_read;
   logic do_load_req;
   logic do_launch_buf;
   logic do_load_miso;
   logic do_shift;
   logic do_shift_rx;
   logic do_sum_set;
   logic do_sum_add;
   logic herr_set;
   logic herr_clear;

   always_comb begin : p_ctrl
      state_next       = state_q;
      cnt_bit_next     = cs_n_i ? 4'd0 : (cnt_bit_q + {3'd0, sck_rise});
      cmd_write_next   = cmd_write_q;
      cmd_cluster_next = cmd_cluster_q;
      cmd_chip_next    = cmd_chip_q;
      cmd_sel_next     = cmd_sel_cur;

      req_valid_next   = req_valid_q;
      req_sel_next     = req_sel_cur;
      hold_next        = 1'b0;
      launch_next      = launch_q;
      launch_lsb_next  = launch_lsb_q;
      local_we_next    = 1'b0;

      read_ready_next  = read_ready_q;
      resp_wait_next   = 1'b0;
      stale_next       = stale_q;

      do_cmd_load      = 1'b0;
      do_addr_inc      = 1'b0;
      do_local_read    = 1'b0;
      do_load_req      = 1'b0;
      do_launch_buf    = 1'b0;
      do_load_miso     = 1'b0;
      do_shift         = 1'b0;
      do_shift_rx      = 1'b0;
      do_sum_set       = 1'b0;
      do_sum_add       = 1'b0;
      herr_set         = 1'b0;
      herr_clear       = 1'b0;

      // Keep req_addr_q and req_data_q constant for two clocks after gnt_i or pin_we_o.
      if (gnt_hit || pin_we) begin
         hold_next = 1'b1;
      end

      // Serve local chip/missing-cluster writes one clock after word end so SUM reuses req_data_q.
      if (local_we_q) begin
         if (cmd_chip_q && (req_addr_q == quartet_pkg::CHIP_SUM)) begin
            do_sum_set = 1'b1;
         end else begin
            do_sum_add = 1'b1;
         end
         if (cmd_chip_q && (req_addr_q == quartet_pkg::CHIP_HERR) && req_data_lsb) begin
            herr_clear = 1'b1;
         end
      end

      // A cluster request granted in this clock completes now; reads answer one clock later.
      if (gnt_hit) begin
         req_valid_next = 1'b0;
         if (cmd_write_q) begin
            do_sum_add = 1'b1;
         end else begin
            resp_wait_next = 1'b1;
         end
      end

      // Capture cluster read response arriving one clock after gnt_i.
      if (resp_wait_q && !stale_q) begin
         read_ready_next = 1'b1;
      end

      // Launch a request that was held back solely to finish the 2-clock hold after the previous grant.
      if (launch_q && !req_locked) begin
         do_load_req    = 1'b1;
         do_launch_buf  = 1'b1;
         do_addr_inc    = 1'b1;
         launch_next    = 1'b0;
         req_valid_next = 1'b1;
         req_sel_next   = cmd_sel_cur;
         stale_next     = 1'b0;
      end

      // SPI state machine: raising cs_n_i aborts an incomplete word but lets a complete request continue.
      if (cs_n_i) begin
         state_next = ST_CMD;
      end else if (sck_rise) begin
         case (state_q)
            ST_CMD: begin
               if (cnt_bit_q == LAST_BIT) begin
                  // New command word: cancels any request still waiting (and flags HERR if it was a write).
                  state_next       = ST_DATA;
                  do_cmd_load      = 1'b1;
                  cmd_write_next   = cmd_in_write;
                  cmd_cluster_next = (cmd_in_cluster < CLUSTER_LIMIT);
                  cmd_chip_next    = (cmd_in_cluster == quartet_pkg::CHIP);
                  cmd_sel_next     = cmd_in_sel;
                  read_ready_next  = 1'b0;
                  launch_next      = 1'b0;
                  if (gnt_hit && !cmd_write_q) begin
                     stale_next = 1'b1;
                  end
                  if (req_valid_q && !gnt_hit) begin
                     req_valid_next = 1'b0;
                     if (cmd_write_q) begin
                        herr_set = 1'b1;
                     end
                  end
               end else begin
                  do_shift    = 1'b1;
                  do_shift_rx = 1'b1;
               end
            end

            ST_DATA: begin
               if (cmd_write_q) begin
                  if (cnt_bit_q == LAST_BIT) begin
                     // Complete write word: serve chip/missing clusters at once, or request the target cluster.
                     if (cmd_cluster_q) begin
                        if (req_valid_q && !gnt_hit) begin
                           herr_set    = 1'b1;
                           do_addr_inc = 1'b1;
                        end else if (req_locked) begin
                           launch_next     = 1'b1;
                           launch_lsb_next = mosi_i;
                        end else begin
                           do_load_req    = 1'b1;
                           do_addr_inc    = 1'b1;
                           req_valid_next = 1'b1;
                           req_sel_next   = cmd_sel_cur;
                        end
                     end else begin
                        do_load_req   = 1'b1;
                        do_addr_inc   = 1'b1;
                        local_we_next = 1'b1;
                     end
                  end else begin
                     do_shift    = 1'b1;
                     do_shift_rx = 1'b1;
                  end
               end else begin
                  // Read transfer: each word is requested at bit 0 of the previous word and loaded into MISO at bit 15.
                  if (cnt_bit_q == 4'd0) begin
                     do_shift        = 1'b1;
                     read_ready_next = 1'b0;
                     if (cmd_cluster_q) begin
                        if (req_valid_q && !gnt_hit) begin
                           herr_set    = 1'b1;
                           do_addr_inc = 1'b1;
                        end else if (req_locked) begin
                           launch_next = 1'b1;
                        end else begin
                           do_load_req    = 1'b1;
                           do_addr_inc    = 1'b1;
                           req_valid_next = 1'b1;
                           req_sel_next   = cmd_sel_cur;
                           stale_next     = 1'b0;
                        end
                     end else begin
                        do_local_read   = 1'b1;
                        do_addr_inc     = 1'b1;
                        read_ready_next = 1'b1;
                     end
                  end else if (cnt_bit_q == LAST_BIT) begin
                     do_load_miso    = 1'b1;
                     read_ready_next = 1'b0;
                     if (!data_ok) begin
                        herr_set = 1'b1;
                        if (req_valid_q || gnt_hit) begin
                           stale_next = 1'b1;
                        end
                     end
                  end else begin
                     do_shift = 1'b1;
                  end
               end
            end

            default: begin
               state_next = ST_CMD;
            end
         endcase
      end

      // W1C: simultaneous raise and clear leaves HERR[0] raised (spec, section 7).
      if (herr_set) begin
         herr_next = 1'b1;
      end else if (herr_clear) begin
         herr_next = 1'b0;
      end else begin
         herr_next = herr_q;
      end

      irq_next = (|irq_i) || ((|irq_err_en_i) && herr_q);
   end

   // Data path: address counter, shift register, MISO, request registers, read data and SUM.
   always_comb begin : p_data
      logic [WORD_W-1:0] sum_a;
      logic [WORD_W-1:0] sum_b;
      logic              shift_in_bit;

      addr_next     = do_cmd_load ? cmd_in_addr : (addr_q + {{(ADDR_W-1){1'b0}}, do_addr_inc});

      // Keep rdata_i (which can come from SRAM) on a single 2:1 mux into rdata_q and MISO.
      rdata_next    = do_local_read ? local_rdata : data_now;

      shift_in_bit  = do_shift_rx ? mosi_i : 1'b0;
      shift_next    = shift_q;
      miso_next     = miso_q;
      if (cs_n_i) begin
         miso_next = 1'b0;
      end else if (do_load_miso) begin
         miso_next  = data_now_msb;
         shift_next = data_now_lo;
      end else if (do_shift) begin
         miso_next  = do_shift_rx ? 1'b0 : shift_msb;
         shift_next = {shift_lo, shift_in_bit};
      end else if (sck_rise) begin
         miso_next  = 1'b0;
      end

      req_addr_next = do_load_req ? addr_q : req_addr_q;
      req_data_next = do_load_req ? {shift_q, do_launch_buf ? launch_lsb_q : mosi_i} : req_data_q;

      // One 16-bit adder handles hold (sum_q + 0), set (0 + req_data_q) and add (sum_q + req_data_q).
      sum_a         = do_sum_set ? '0 : sum_q;
      sum_b         = (do_sum_set || do_sum_add) ? req_data_q : '0;
      sum_next      = sum_a + sum_b;
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         state_q       <= ST_CMD;
         sck_q         <= 1'b0;
         cnt_bit_q     <= '0;
         cmd_write_q   <= 1'b0;
         cmd_cluster_q <= 1'b0;
         cmd_chip_q    <= 1'b0;
         addr_q        <= '0;
         shift_q       <= '0;
         miso_q        <= 1'b0;
         irq_q         <= 1'b0;
         req_valid_q   <= 1'b0;
         req_addr_q    <= '0;
         req_data_q    <= '0;
         hold_q        <= 1'b0;
         launch_q      <= 1'b0;
         launch_lsb_q  <= 1'b0;
         rdata_q       <= '0;
         read_ready_q  <= 1'b0;
         resp_wait_q   <= 1'b0;
         stale_q       <= 1'b0;
         sum_q         <= '0;
         herr_q        <= 1'b0;
         local_we_q    <= 1'b0;
      end else begin
         state_q       <= state_next;
         sck_q         <= sck_i;
         cnt_bit_q     <= cnt_bit_next;
         cmd_write_q   <= cmd_write_next;
         cmd_cluster_q <= cmd_cluster_next;
         cmd_chip_q    <= cmd_chip_next;
         addr_q        <= addr_next;
         shift_q       <= shift_next;
         miso_q        <= miso_next;
         irq_q         <= irq_next;
         req_valid_q   <= req_valid_next;
         req_addr_q    <= req_addr_next;
         req_data_q    <= req_data_next;
         hold_q        <= hold_next;
         launch_q      <= launch_next;
         launch_lsb_q  <= launch_lsb_next;
         rdata_q       <= rdata_next;
         read_ready_q  <= read_ready_next;
         resp_wait_q   <= resp_wait_next;
         stale_q       <= stale_next;
         sum_q         <= sum_next;
         herr_q        <= herr_next;
         local_we_q    <= local_we_next;
      end
   end

   assign miso_o     = miso_q;
   assign irq_o      = irq_q;
   assign req_o      = {req_valid_q, cmd_write_q, req_addr_q, req_data_q};
   assign pin_we_o   = pin_we;
   assign pin_addr_o = req_addr_q[3:0];
   assign pin_data_o = req_data_q;

endmodule
