// ----------------------------------------------------------------------------
// Module    : host_req
// Purpose   : turns each word of a transfer of the host into one access to a cluster or to the registers of the chip
//             (spec, section 12).
// Interface : the events cmd_i, written_i, want_i and take_i come from host_spi, never two at once. req_o stays the
//             same until gnt_i, or until a new command cancels it. Its address and data keep still in the clock of
//             gnt_i or chip_we_o and in the next two: the gate of a configuration latch opens in the first of them.
// Latency   : a request starts one clock after its event. The answer of a cluster comes one clock after gnt_i.
// ----------------------------------------------------------------------------
module host_req #(
   parameter int unsigned N_CLUSTER = 1
) (
   input  logic                       clk,
   input  logic                       rst_n,
   // from and to the SPI
   input  logic [15:0]                word_i,
   input  logic                       cmd_i,
   input  logic                       written_i,
   input  logic                       want_i,
   input  logic                       take_i,
   output logic [15:0]                rdata_o,
   // clusters
   output quartet_pkg::bus_req_t      req_o,
   output logic [N_CLUSTER-1:0]       req_sel_o,   // one hot
   input  logic [N_CLUSTER-1:0]       gnt_i,
   input  logic [N_CLUSTER-1:0][15:0] rdata_i,
   // registers of the chip. The write has the address and the data of req_o
   output logic                       chip_we_o,
   output logic [11:0]                chip_raddr_o,
   input  logic [15:0]                chip_rdata_i, // in the same clock
   // for the registers SUM and HERR
   output logic                       served_o,    // a write has been performed, wherever it went
   output logic                       lost_o       // a word was lost, or the data of a read came too late
);

   localparam int unsigned WORD_W    = quartet_pkg::WORD_W;
   localparam int unsigned ADDR_W    = quartet_pkg::ADDR_W;
   localparam int unsigned CLUSTER_W = quartet_pkg::CLUSTER_W;
   localparam logic [CLUSTER_W-1:0] CLUSTER_LIMIT = CLUSTER_W'(N_CLUSTER);

   // The access to a cluster. Bit 0 of the code is req_o.valid, straight from its flip-flop.
   typedef enum logic [2:0] {
      IDLE      = 3'b000,
      WAIT      = 3'b001,                          // the request is there until it is served
      HOLD      = 3'b010,                          // it was served in the clock before: address and data keep still
      HOLD_NEXT = 3'b110,                          // the same, and there is another word already
      NEXT      = 3'b100                           // that word can take its place now
   } state_t;

   // Synthesis keeps these codes. In a one-hot code, the value with no bit set would have no way out.
   (* fsm_encoding = "none" *)
   state_t               state_q, state_next;

   logic                 write_q, write_next;      // the command: its direction, where it goes, and the next address
   logic                 cluster_q, cluster_next;  // to a cluster that exists
   logic                 chip_q, chip_next;        // to the registers of the chip
   logic [ADDR_W-1:0]    addr_q, addr_next;

   logic [ADDR_W-1:0]    req_addr_q, req_addr_next;
   logic [WORD_W-1:0]    req_data_q, req_data_next;
   logic                 bit0_q, bit0_next;        // of the word of HOLD_NEXT and NEXT. The SPI keeps the other bits
   logic                 local_we_q;               // a write that is not for a cluster is performed in this clock

   logic [WORD_W-1:0]    rdata_q, rdata_next;      // the last word read, which goes out again if the next one is late
   logic                 ready_q, ready_next;      // rdata_q has the word that the host is waiting for
   logic                 answer_q, answer_next;    // the cluster answers in this clock
   logic                 late_q, late_next;        // what is asked now is no longer waited for

   logic                 word_write, word_bit0;    // parts of word_i
   logic [CLUSTER_W-1:0] word_cluster;
   logic [ADDR_W-1:0]    word_addr;
   logic [WORD_W-2:0]    word_high;
   logic [WORD_W-1:0]    cluster_rdata;
   logic                 waiting, granted;
   logic                 ask, load, skip;          // a word for a cluster: it arrives, becomes the request, is lost
   logic                 local_read, local_write;

   assign word_write   = word_i[WORD_W-1];
   assign word_cluster = word_i[ADDR_W +: CLUSTER_W];
   assign word_addr    = word_i[ADDR_W-1:0];
   assign word_high    = word_i[WORD_W-1:1];
   assign word_bit0    = word_i[0];
   assign waiting      = (state_q == WAIT);
   assign ask          = (written_i || want_i) && cluster_q;
   assign local_write  = written_i && !cluster_q;
   assign local_read   = want_i && !cluster_q;

   // With one cluster there is nothing to choose, and no flip-flops for it (S-07).
   if (N_CLUSTER == 2) begin : g_two
      logic sel_cmd_q, sel_req_q;                  // number of the cluster: of the command, and of the request

      always_ff @(posedge clk or negedge rst_n) begin : p_sel
         if (!rst_n) begin
            sel_cmd_q <= 1'b0;
            sel_req_q <= 1'b0;
         end else begin
            if (cmd_i) begin
               sel_cmd_q <= word_cluster[0];
            end
            if (load) begin
               sel_req_q <= sel_cmd_q;
            end
         end
      end

      assign req_sel_o     = {waiting && sel_req_q, waiting && !sel_req_q};
      assign granted       = waiting && (sel_req_q ? gnt_i[1] : gnt_i[0]);
      assign cluster_rdata = sel_req_q ? rdata_i[1] : rdata_i[0];
   end else begin : g_one
      assign req_sel_o     = {waiting};
      assign granted       = waiting && gnt_i[0];
      assign cluster_rdata = rdata_i[0];
   end

   // ---- The request ----
   always_comb begin : p_state_next
      state_next = state_q;
      load       = 1'b0;
      skip       = 1'b0;
      case (state_q)
         IDLE: begin
            load = ask;
         end
         WAIT: begin
            if (granted && ask) begin
               state_next = HOLD_NEXT;
            end else if (granted) begin
               state_next = HOLD;
            end else if (cmd_i) begin
               state_next = IDLE;
            end else begin
               skip = ask;
            end
         end
         HOLD: begin
            if (ask) begin
               state_next = NEXT;
            end else begin
               state_next = IDLE;
            end
         end
         HOLD_NEXT: begin
            state_next = NEXT;
         end
         NEXT: begin
            load = 1'b1;
         end
         default: begin
            state_next = IDLE;
         end
      endcase
      if (load) begin
         state_next = WAIT;
      end
   end

   always_comb begin : p_request_next
      write_next    = write_q;
      cluster_next  = cluster_q;
      chip_next     = chip_q;
      addr_next     = addr_q;
      req_addr_next = req_addr_q;
      req_data_next = req_data_q;
      bit0_next     = written_i ? word_bit0 : bit0_q;
      if (cmd_i) begin
         write_next   = word_write;
         cluster_next = (word_cluster < CLUSTER_LIMIT);
         chip_next    = (word_cluster == quartet_pkg::CHIP);
         addr_next    = word_addr;
      end else if (load || skip || local_write || local_read) begin
         addr_next    = addr_q + ADDR_W'(1);
      end
      if (load || local_write) begin
         req_addr_next = addr_q;
         req_data_next = {word_high, (state_q == NEXT) ? bit0_q : word_bit0};
      end
   end

   // ---- The answer of a read ----
   assign rdata_o = answer_q ? cluster_rdata : rdata_q;

   always_comb begin : p_answer_next
      answer_next = granted && !write_q;
      rdata_next  = local_read ? (chip_q ? chip_rdata_i : '0) : rdata_o;
      ready_next  = ready_q || (answer_q && !late_q);
      late_next   = late_q && !load;
      lost_o      = skip || (waiting && !granted && cmd_i && write_q);
      if (cmd_i || take_i || want_i) begin
         ready_next = local_read;
      end
      if (cmd_i && answer_next) begin
         late_next = 1'b1;
      end
      if (take_i && !ready_q && !(answer_q && !late_q)) begin
         lost_o = 1'b1;
         if (waiting) begin
            late_next = 1'b1;
         end
      end
   end

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         state_q    <= IDLE;
         write_q    <= 1'b0;
         cluster_q  <= 1'b0;
         chip_q     <= 1'b0;
         addr_q     <= '0;
         req_addr_q <= '0;
         req_data_q <= '0;
         bit0_q     <= 1'b0;
         local_we_q <= 1'b0;
         rdata_q    <= '0;
         ready_q    <= 1'b0;
         answer_q   <= 1'b0;
         late_q     <= 1'b0;
      end else begin
         state_q    <= state_next;
         write_q    <= write_next;
         cluster_q  <= cluster_next;
         chip_q     <= chip_next;
         addr_q     <= addr_next;
         req_addr_q <= req_addr_next;
         req_data_q <= req_data_next;
         bit0_q     <= bit0_next;
         local_we_q <= local_write;
         rdata_q    <= rdata_next;
         ready_q    <= ready_next;
         answer_q   <= answer_next;
         late_q     <= late_next;
      end
   end

   assign req_o        = {waiting, write_q, req_addr_q, req_data_q};
   assign chip_we_o    = local_we_q && chip_q;
   assign chip_raddr_o = addr_q;
   assign served_o     = local_we_q || (granted && write_q);

endmodule
