// ----------------------------------------------------------------------------
// Module    : lu_crc
// Purpose   : CRC of a line unit, bit by bit, with the word of it that is sent (spec, section 9).
// Interface : load_seed_i loads seed_i and takes priority over crc_valid_i. crc_half_o selects the upper or lower
//             16-bit half of the next CRC value (including this clock's bit) and applies crcinv_i; lu_tx shifts CRC
//             bits out from bit 15 downward so no 16-bit bit-reversal multiplexer is needed here.
// Latency   : crc_o and crc_msb_o update at the end of the clock. crc_half_o reflects this clock's bit combinationally.
// ----------------------------------------------------------------------------
module lu_crc (
   input  logic        clk,
   input  logic        rst_n,
   input  logic        load_seed_i,
   input  logic        crc_valid_i,
   input  logic        crc_bit_i,
   input  logic [31:0] poly_i,
   input  logic [31:0] seed_i,
   input  logic        crcinv_i,
   input  logic        half_i,
   output logic [31:0] crc_o,
   output logic        crc_msb_o,
   output logic [15:0] crc_half_o
);

   localparam int unsigned CRC_W  = 32;
   localparam int unsigned WORD_W = quartet_pkg::WORD_W;
   localparam int unsigned MSB_I  = CRC_W - 1;

   logic [CRC_W-1:0]  crc_q, crc_next, crc_step;
   logic              crc_fb;
   logic [WORD_W-1:0] raw_half;

   // Data path: next CRC value (v in the specification) and 16-bit half for transmission.
   assign crc_fb   = crc_q[MSB_I] ^ crc_bit_i;
   assign crc_step = {crc_q[MSB_I-1:0], 1'b0} ^ (crc_fb ? poly_i : '0);

   always_comb begin : p_data_next
      if (load_seed_i) begin
         crc_next = seed_i;
      end else if (crc_valid_i) begin
         crc_next = crc_step;
      end else begin
         crc_next = crc_q;
      end
   end

   assign raw_half   = half_i ? crc_next[WORD_W-1:0] : crc_next[CRC_W-1:WORD_W];
   assign crc_half_o = crcinv_i ? ~raw_half : raw_half;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         crc_q <= '0;
      end else begin
         crc_q <= crc_next;
      end
   end

   assign crc_o     = crc_q;
   assign crc_msb_o = crc_q[MSB_I];

endmodule
