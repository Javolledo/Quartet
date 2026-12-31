// ----------------------------------------------------------------------------
// Module    : cluster_flags
// Purpose   : mailbox flags, line unit flags and host events of a cluster (spec, section 8).
// Interface : the thread that executes looks at eight flags and may take those that it found. A flag that is raised and cleared
//             in the same clock stays raised.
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

   // TODO: not written yet. The outputs are idle.
   assign seen_o         = '0;
   assign other_set_o    = '0;
   assign open_o         = '0;
   assign deny_o         = 1'b0;
   assign host_event_o   = '0;
   assign flags_o        = '0;

endmodule
