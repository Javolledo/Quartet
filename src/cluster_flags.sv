// ----------------------------------------------------------------------------
// Module    : cluster_flags
// Purpose   : mailbox flags, line unit flags and host events of a cluster (spec, section 8).
// Interface : the thread that executes looks at eight flags and may take those that it found. A flag that is raised
//             and cleared in the same clock stays raised.
// Latency   : seen_o answers in the same clock. A raised flag can be seen from the next clock.
// ----------------------------------------------------------------------------
module cluster_flags (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic [1:0]                thread_i,     // thread that executes
   input  logic [3:0][1:0]           thread_group_i,
   input  logic [1:0][1:0]           lu_group_i,
   input  logic [3:0]                mail_open_i,
   // waite and teste
   input  logic                      look_i,
   input  logic                      look_line_i,
   input  logic [7:0]                look_mask_i,
   output logic [7:0]                seen_o,
   input  logic                      take_i,
   // signal, notify, signalx
   input  quartet_pkg::sig_kind_t    sig_kind_i,
   input  logic [7:0]                sig_mask_i,
   output logic [7:0]                other_set_o,  // signalx: mailbox flags to raise in the other cluster
   input  logic [7:0]                other_set_i,  // the same from the other cluster, already checked
   output logic [7:0]                open_o,       // mailbox flags that the other cluster may raise
   input  logic [7:0]                other_open_i, // the same of the other cluster. Zero if there is only one
   output logic                      deny_o,       // the thread that executes asked for something of another group
   // line units
   input  logic [1:0][3:0]           lu_raise_i,
   input  logic [1:0]                rxd_read_i,   // clears RXF
   // host
   input  logic [15:0]               flags_clear_i,
   input  logic [7:0]                mail_set_i,
   input  logic [7:0]                host_event_clear_i,
   output logic [7:0]                host_event_o,
   output logic [15:0]               flags_o
);

   localparam int unsigned N_MAIL    = 2 * quartet_pkg::N_THREAD;  // waive L-08: two mailbox flags per thread
   localparam int unsigned N_LU_FLAG = 4;                          // flags of a line unit
   localparam int unsigned N_LU_ALL  = N_LU_FLAG * quartet_pkg::N_LU;

   logic [N_MAIL-1:0]         mail_q, mail_next;
   logic [N_MAIL-1:0]         hev_q, hev_next;
   logic [N_LU_ALL-1:0]       lu_q, lu_next;       // line unit 0 in the low half, line unit 1 in the high half

   logic [1:0]                group;               // of the thread that executes
   logic                      unit;                // line unit of that thread
   logic [2:0]                own_mail;            // number of the first mailbox flag of that thread
   logic [N_MAIL-1:0]         own_pair;            // its two mailbox flags

   logic [1:0]                lu_allowed;
   logic [N_LU_ALL-1:0]       lu_asked, lu_found;  // by line unit, not by the order of the mask
   logic [1:0]                mail_found;

   logic [N_MAIL-1:0]         target;              // signal and signalx: the mask, by flag of the cluster
   logic [N_MAIL-1:0]         allowed;
   logic                      sig_cluster, sig_other, sig_host;
   logic [N_MAIL-1:0]         signal_set, notify_set;
   logic                      signal_deny, look_deny;

   logic [N_MAIL-1:0]         mail_taken;
   logic [N_LU_ALL-1:0]       lu_taken, lu_read;

   assign group    = thread_group_i[thread_i];
   assign unit     = thread_i[1];
   assign own_mail = {thread_i, 1'b0};

   // ---- waite and teste ----
   // The mask of the line flags names its own unit first. Swapping its halves for unit 1 gives the order of the units,
   // and the same swap gives the answer back in the order of the mask.
   assign lu_asked   = unit ? {look_mask_i[N_LU_FLAG-1:0], look_mask_i[N_LU_ALL-1:N_LU_FLAG]} : look_mask_i;
   assign lu_allowed = {lu_group_i[1] == group, lu_group_i[0] == group};
   assign lu_found   = lu_asked & lu_q & {{N_LU_FLAG{lu_allowed[1]}}, {N_LU_FLAG{lu_allowed[0]}}};
   assign mail_found = mail_q[own_mail +: 2] & look_mask_i[1:0];

   assign seen_o = !look_line_i ? N_MAIL'(mail_found) :
                   unit         ? {lu_found[N_LU_FLAG-1:0], lu_found[N_LU_ALL-1:N_LU_FLAG]} : lu_found;

   assign look_deny = look_i && look_line_i && ((|lu_asked[N_LU_FLAG-1:0] && !lu_allowed[0]) ||
                                                (|lu_asked[N_LU_ALL-1:N_LU_FLAG] && !lu_allowed[1]));

   // ---- signal, signalx, notify ----
   assign sig_cluster = sig_kind_i == quartet_pkg::SIG_CLUSTER;
   assign sig_other   = sig_kind_i == quartet_pkg::SIG_OTHER;
   assign sig_host    = sig_kind_i == quartet_pkg::SIG_HOST;

   // Bits 2k+1 : 2k of the mask are for thread t XOR k: on the number of the flag, that is an XOR with 2t.
   // allowed: the mailboxes of this cluster for signal, of the other one for signalx.
   always_comb begin : p_thread
      for (int f = 0; f < N_MAIL; f++) begin
         target[f] = sig_mask_i[3'(f) ^ own_mail];
      end
      for (int t = 0; t < quartet_pkg::N_THREAD; t++) begin
         own_pair[2*t +: 2] = {2{thread_i == 2'(t)}};
         open_o[2*t +: 2]   = {2{mail_open_i[t]}};
         allowed[2*t +: 2]  = sig_other ? other_open_i[2*t +: 2] : {2{mail_open_i[t] || thread_group_i[t] == group}};
      end
   end

   assign signal_set  = {N_MAIL{sig_cluster}} & target & allowed;
   assign other_set_o = {N_MAIL{sig_other}} & target & allowed;
   assign notify_set  = {N_MAIL{sig_host}} & own_pair & {quartet_pkg::N_THREAD{sig_mask_i[1:0]}};
   assign signal_deny = (sig_cluster || sig_other) && |(target & ~allowed);

   assign deny_o = signal_deny || look_deny;

   // ---- The flags. First what clears, then what raises, so that a raise wins ----
   assign mail_taken = {N_MAIL{take_i && !look_line_i}} & own_pair & {quartet_pkg::N_THREAD{mail_found}};
   assign lu_taken   = {N_LU_ALL{take_i && look_line_i}} & lu_found;
   assign lu_read    = {N_LU_FLAG'(rxd_read_i[1]) << quartet_pkg::FLAG_RXF,
                        N_LU_FLAG'(rxd_read_i[0]) << quartet_pkg::FLAG_RXF};

   assign mail_next = (mail_q & ~(flags_clear_i[N_MAIL-1:0] | mail_taken)) | mail_set_i | signal_set | other_set_i;
   assign lu_next   = (lu_q & ~(flags_clear_i[N_MAIL+N_LU_ALL-1:N_MAIL] | lu_taken | lu_read)) | lu_raise_i;
   assign hev_next  = (hev_q & ~host_event_clear_i) | notify_set;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         mail_q <= '0;
         lu_q   <= '0;
         hev_q  <= '0;
      end else begin
         mail_q <= mail_next;
         lu_q   <= lu_next;
         hev_q  <= hev_next;
      end
   end

   assign host_event_o = hev_q;
   assign flags_o      = {lu_q, mail_q};

endmodule
