// ----------------------------------------------------------------------------
// Two copies of the whole chip, a and b, with the same clock, reset and protocol pins. Everything of group g of cluster k is
// equal in both, everything else is free. rows.svh, written by isolation.py from its table of owners, says which flip-flops
// belong to whom. This file says what may be assumed.
//
// A lemma is one step: in the first clock (step = 0) every row holds and the assumptions below hold. In the next one (step = 1) the
// row of the lemma has to hold again. The first clock is any state, reachable or not, so the lemmas together are an induction.
// ----------------------------------------------------------------------------
module isolation #(
   parameter int unsigned N = 1                    // clusters
) (
   input logic        clk,
   input logic        rst_n,
   input logic        step,
   input logic [1:0]  any_g,                       // the group: any
   input logic        any_k,                       // its cluster: any
   input logic        any_idle,                    // 1: the host does nothing at all. 0: it does nothing of g
   input logic [3:0]  without,                     // leaves out one assumption, to see that it is needed. 15: none
   input logic [12:0] pins,                        // uio[0..7], ui_in[3..7]: the same in both
   input logic [2:0]  spi_a,                       // the pins of the host port: free in each copy
   input logic [2:0]  spi_b
);
   localparam int A = 0;
   localparam int B = 1;

   logic [1:0] g, g_q;                             // the same in both clocks
   logic       k, k_q, idle, idle_q;
   assign {idle, k, g} = step ? {idle_q, k_q, g_q} : {any_idle, any_k, any_g};
   always_ff @(posedge clk) begin
      {idle_q, k_q, g_q} <= {idle, k, g};
   end

   logic [1:0][7:0] uo_out, uio_out, uio_oe;

   tt_um_javolledo_quartet #(.N_CLUSTER(N)) a (.ui_in({pins[12:8], spi_a}), .uo_out(uo_out[A]), .uio_in(pins[7:0]), .uio_out(uio_out[A]),
                                     .uio_oe(uio_oe[A]), .ena(1'b1), .clk(clk), .rst_n(rst_n));
   tt_um_javolledo_quartet #(.N_CLUSTER(N)) b (.ui_in({pins[12:8], spi_b}), .uo_out(uo_out[B]), .uio_in(pins[7:0]), .uio_out(uio_out[B]),
                                     .uio_oe(uio_oe[B]), .ena(1'b1), .clk(clk), .rst_n(rst_n));

`include "probes.svh"

   // ---- What belongs to group g of cluster k. The configuration is the one of copy a: the rows say that b has the same ----
   logic [N-1:0][3:0] own_thread;                  // by number of thread
   logic [N-1:0][3:0] own_place;                   // by place in the pipeline: place n executed n clocks ago
   logic [N-1:0][1:0] own_lu;
   logic [N-1:0][7:0] own_block;
   logic [1:0][13:0]  own_pin;                     // here each copy has its own words
   logic [1:0]        turn;                        // the thread that executes
   logic [3:0][1:0]   place;                       // the thread in each place

   assign turn = time_q[A][1:0];
   for (genvar n = 0; n < 4; n++) begin : g_place
      assign place[n] = turn - 2'(n);
   end

   for (genvar c = 0; c < N; c++) begin : g_own
      for (genvar t = 0; t < 4; t++) begin : g_thread
         assign own_thread[c][t] = (k == c) && (group_word[A][c][2*t +: 2] == g);
         assign own_place[c][t]  = own_thread[c][place[t]];
      end
      for (genvar u = 0; u < 2; u++) begin : g_lu
         assign own_lu[c][u] = (k == c) && (group_word[A][c][8 + 2*u +: 2] == g);
      end
      for (genvar m = 0; m < 8; m++) begin : g_block
         assign own_block[c][m] = (k == c) && (memgrp_word[A][c][2*m +: 2] == g);
      end
   end
   for (genvar i = 0; i < 2; i++) begin : g_copy
      for (genvar p = 0; p < 14; p++) begin : g_pin
         assign own_pin[i][p] = (pin_word[i][p][2:0] == {k, g});
      end
   end

   // ---- What group g does. From copy a only: that b does the same is part of what is proved ----
   logic [N-1:0] reads_data, reads_line, reads_psel, mail_open;
   for (genvar c = 0; c < N; c++) begin : g_reads
      logic [3:0]  instr_op, page;
      logic [11:0] addr;
      logic        load, look, look_own, look_other, unit, other_unit;

      assign instr_op = x_instr[A][c][15:12];
      assign unit     = turn[1];
      assign other_unit = !turn[1];
      assign addr     = bus_req[A][c][27:16];
      assign page     = addr[11:8];
      assign load     = own_place[c][0] && bus_req[A][c][29] && !bus_req[A][c][28];

      // "Group g reads nothing of the others: neither their memory and line units, [...] nor system registers other than TIMEL,
      // TIMEH and PINS". Only the registers that can be read count: RUN, FLAGS, HEV, ERR, ERR2 and PC0 to PC3.
      assign reads_data[c] = load && ((addr[11:10] == 2'b00 && !own_block[c][addr[9:7]])
                                   || (page == 4'h4 && !own_lu[c][0])
                                   || (page == 4'h5 && !own_lu[c][1])
                                   || (page == 4'h6 && (addr[7:0] == 8'h00 || addr[7:0] == 8'h04 || addr[7:0] == 8'h06 || addr[7:0] == 8'h07
                                                          || addr[7:0] == 8'h08 || addr[7:2] == 6'h04)));

      // "nor lines of their units": the pins 13 and 14 of in and waitp. in with q takes the four pins 12 to 15.
      assign look       = own_place[c][0] && x_run[A][c] && run[A][c][turn] && (instr_op == 4'h7 || instr_op == 4'h9)
                          && x_instr[A][c][11:10] == 2'b11;
      assign look_own   = x_instr[A][c][9:8] == 2'd1 || (instr_op == 4'h7 && x_instr[A][c][4]);
      assign look_other = x_instr[A][c][9:8] == 2'd2 || (instr_op == 4'h7 && x_instr[A][c][4]);
      assign reads_line[c] = look && ((look_own && !own_lu[c][unit]) || (look_other && !own_lu[c][other_unit]));

      // "nor lines of their units": the values 13 and 14 of PSEL.
      logic [7:0]  foreign;                        // by line unit and field of its PSEL
      for (genvar u = 0; u < 2; u++) begin : g_lu
         for (genvar i = 0; i < 4; i++) begin : g_field
            assign foreign[4*u + i] = own_lu[c][u] && !own_lu[c][1-u] && (psel[A][c][u][4*i +: 4] == 4'd13 || psel[A][c][u][4*i +: 4] == 4'd14);
         end
      end
      assign reads_psel[c] = |foreign;

      // "nobody outside raises its mailbox flags, which is certain while its mailboxes are closed"
      assign mail_open[c] = |(own_thread[c] & group_word[A][c][15:12]);
   end

   // ---- What the host does, in each copy. The text says "the host does nothing". Less is enough: it touches nothing of g. It may
   // load and read the others, start and stop their threads, and do so differently in a and in b. The lemma "quiet" shows that a
   // host that does nothing also does nothing of this list ----
   logic [1:0][N-1:0] host_config, host_run, host_clear, host_write, host_rxd;
   logic [1:0]        host_pin;
   for (genvar i = 0; i < 2; i++) begin : g_host
      for (genvar c = 0; c < N; c++) begin : g_cluster
         logic        we, sys;
         logic [11:0] addr;
         logic [15:0] data, own_flags, own_err;
         logic [7:0]  own_mail;
         logic [5:0]  own_err2;

         assign addr = host_req[i][c][27:16];
         assign data = host_req[i][c][15:0];
         assign we   = host_req[i][c][29] && host_req[i][c][28];
         assign sys  = we && addr[11:8] == 4'h6;
         for (genvar t = 0; t < 4; t++) begin : g_thread
            assign own_mail[2*t +: 2] = {2{own_thread[c][t]}};
            assign own_err[4*t +: 4]  = {4{own_thread[c][t]}};
         end
         assign own_flags = {{4{own_lu[c][1]}}, {4{own_lu[c][0]}}, own_mail};
         assign own_err2  = {3{own_lu[c]}};

         assign host_config[i][c] = (sys && (addr[7:0] == 8'h01 || addr[7:0] == 8'h02)) || we_memgrp[i][c];
         assign host_run[i][c]    = sys && addr[7:0] == 8'h00 && |((data[3:0] ^ run[i][c]) & own_thread[c]);
         assign host_clear[i][c]  = sys && ((addr[7:0] == 8'h04 && |(data & own_flags))
                                         || (addr[7:0] == 8'h05 && |(data[7:0] & own_mail))
                                         || (addr[7:0] == 8'h06 && |(data[7:0] & own_mail))
                                         || (addr[7:0] == 8'h07 && |(data & own_err))
                                         || (addr[7:0] == 8'h08 && |(data[5:0] & own_err2)));
         assign host_write[i][c]  = we && ((addr[11:10] == 2'b00 && own_block[c][addr[9:7]])
                                        || (addr[11:8] == 4'h4 && own_lu[c][0]) || (addr[11:8] == 4'h5 && own_lu[c][1]));
         assign host_rxd[i][c]    = host_req[i][c][29] && !we && addr[7:0] == 8'h02
                                    && ((addr[11:8] == 4'h4 && own_lu[c][0]) || (addr[11:8] == 4'h5 && own_lu[c][1]));
      end
      // A word PINn of g is not written, and no pin is given to g.
      logic [13:0] pin_hit;
      for (genvar p = 0; p < 14; p++) begin : g_pin
         assign pin_hit[p] = pin_we[i] && pin_addr[i] == 4'(p) && (own_pin[i][p] || pin_data[i][2:0] == {k, g});
      end
      assign host_pin[i] = |pin_hit;
   end

   // ---- The memories: a read may return any word, but the same in both copies when these three things are equal ----
   logic [N-1:0] same_prog, same_data;
   for (genvar c = 0; c < N; c++) begin : g_mem
      logic fetch, load;
      // The words that a thread of g fetches: "differ only in [...] words of program memory that group g does not fetch".
      assign fetch        = own_place[c][2] && run[A][c][place[2]] && run[B][c][place[2]];
      assign same_prog[c] = !(fetch && prog_addr[A][c] == prog_addr[B][c]) || prog_word[A][c] == prog_word[B][c];
      // The words of the blocks of g: the lemma "write" shows that both copies write them at the same time with the same data.
      assign load         = data_en[A][c] && data_en[B][c] && !data_we[A][c] && !data_we[B][c] && data_addr[A][c] == data_addr[B][c];
      assign same_data[c] = !(load && own_block[c][data_addr[A][c][9:7]]) || data_word[A][c] == data_word[B][c];
   end

   // ---- Writes to the blocks of g ----
   (* keep *) logic [N-1:0] same_write;
   for (genvar c = 0; c < N; c++) begin : g_write
      logic [1:0] w;
      for (genvar i = 0; i < 2; i++) begin : g_copy
         assign w[i] = data_en[i][c] && data_we[i][c] && own_block[c][data_addr[i][c][9:7]];
      end
      assign same_write[c] = (w == 2'b00) || (w == 2'b11 && data_addr[A][c] == data_addr[B][c] && data_wdata[A][c] == data_wdata[B][c]);
   end

   // ---- The pins themselves ----
   (* keep *) logic [13:0] same_out;
   for (genvar p = 0; p < 14; p++) begin : g_out
      if (p < 8) begin : g_uio
         assign same_out[p] = !own_pin[A][p] || {uio_out[A][p], uio_oe[A][p]} == {uio_out[B][p], uio_oe[B][p]};
      end else begin : g_uo
         localparam int BIT = (p < 10) ? p - 8 : p - 6;
         assign same_out[p] = !own_pin[A][p] || uo_out[A][BIT] == uo_out[B][BIT];
      end
   end

   // ---- The assumptions ----
   logic       nothing_of_g;                       // the host does nothing of g
   logic [9:0] holds;
   logic       assumptions;

   assign nothing_of_g = ~|{host_config, host_run, host_clear, host_write, host_rxd, host_pin};

   assign holds[0] = ~|reads_data;
   assign holds[1] = ~|reads_line;
   assign holds[2] = ~|reads_psel;
   assign holds[3] = ~|mail_open;
   assign holds[4] = &same_prog;
   assign holds[5] = &same_data;
   assign holds[6] = idle || ~|{host_config, host_pin};
   assign holds[7] = idle || ~|{host_run, host_clear};
   assign holds[8] = idle || ~|{host_write, host_rxd};
   assign holds[9] = !idle || (quiet && spi_a[0] && spi_b[0]);   // the select of the host port is high, and nothing is on its way

   always_comb begin
      assumptions = rst_n && (N == 2 || !k);
      for (int i = 0; i < 10; i++) begin
         if (!holds[i] && without != 4'(i)) begin
            assumptions = 1'b0;
         end
      end
   end

`include "rows.svh"

`ifndef WITNESS
   always_comb begin
      if (!step) begin
         assume (assumptions);
         assume (&rows);
         // The two facts about memories and pins that are not a flip-flop. They hold in the same clock.
         write: assert (&same_write);
         out:   assert (&same_out);
      end
      // "The host does nothing" is a case of "the host does nothing of g", and stays true.
      if (idle) begin
         quiet_host: assert (step ? quiet : nothing_of_g);
      end
   end
`endif
endmodule
