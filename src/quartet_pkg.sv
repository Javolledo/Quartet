// ----------------------------------------------------------------------------
// Package   : quartet_pkg
// Purpose   : sizes, encodings, addresses and types of docs/spec.md. The numbers in the logic come from here.
// ----------------------------------------------------------------------------
package quartet_pkg;

   // Sizes. The number of clusters and of LUTs are parameters of the modules.
   localparam int unsigned N_THREAD = 4;
   localparam int unsigned N_LU     = 2;           // line units per cluster
   localparam int unsigned N_LINE   = 4;           // outputs of a line unit to the pins
   localparam int unsigned N_IN     = 13;          // protocol inputs: uio[0..7], ui_in[3..7]
   localparam int unsigned N_OUT    = 14;          // protocol outputs: uio[0..7], uo_out[0,1,4..7]
   localparam int unsigned N_UIO    = 8;           // the first ones, which can be released
   localparam int unsigned N_BLOCK  = 8;           // blocks of data memory with their own group
   localparam int unsigned WORD_W   = 16;
   localparam int unsigned ADDR_W   = 12;          // address inside a cluster
   localparam int unsigned MEM_W    = 10;          // address inside a memory
   localparam int unsigned TIME_W   = 32;
   localparam int unsigned CLUSTER_W = 3;          // cluster field of the first word of the host

   // Instructions, bits 15:12
   localparam logic [3:0] OP_CTRL  = 4'h0;
   localparam logic [3:0] OP_LDI   = 4'h1;
   localparam logic [3:0] OP_ADDI  = 4'h2;
   localparam logic [3:0] OP_ALU   = 4'h3;
   localparam logic [3:0] OP_JUMP  = 4'h4;
   localparam logic [3:0] OP_DJNZ  = 4'h5;
   localparam logic [3:0] OP_OUT   = 4'h6;
   localparam logic [3:0] OP_IN    = 4'h7;
   localparam logic [3:0] OP_PIN   = 4'h8;
   localparam logic [3:0] OP_WAITP = 4'h9;
   localparam logic [3:0] OP_TIME  = 4'hA;
   localparam logic [3:0] OP_LD    = 4'hB;
   localparam logic [3:0] OP_ST    = 4'hC;
   localparam logic [3:0] OP_CMPI  = 4'hD;
   localparam logic [3:0] OP_JAL   = 4'hE;
   localparam logic [3:0] OP_WAITE = 4'hF;

   // Every code of the text is here, also the ones that the blocks reach as the default of a case.
   // verilator lint_off UNUSEDPARAM
   // OP_CTRL, bits 11:8
   localparam logic [3:0] CTRL_NOP     = 4'h0;
   localparam logic [3:0] CTRL_SIGNAL  = 4'h1;
   localparam logic [3:0] CTRL_NOTIFY  = 4'h2;
   localparam logic [3:0] CTRL_SIGNALX = 4'h3;

   // OP_ALU, bits 3:0
   localparam logic [3:0] FN_ADD  = 4'h0;
   localparam logic [3:0] FN_SUB  = 4'h1;
   localparam logic [3:0] FN_AND  = 4'h2;
   localparam logic [3:0] FN_OR   = 4'h3;
   localparam logic [3:0] FN_XOR  = 4'h4;
   localparam logic [3:0] FN_NOT  = 4'h5;
   localparam logic [3:0] FN_SHL  = 4'h6;
   localparam logic [3:0] FN_SHR  = 4'h7;
   localparam logic [3:0] FN_MOV  = 4'h8;
   localparam logic [3:0] FN_SWAP = 4'h9;
   localparam logic [3:0] FN_PAR  = 4'hA;
   localparam logic [3:0] FN_NOW  = 4'hB;
   localparam logic [3:0] FN_NOWH = 4'hC;
   localparam logic [3:0] FN_CMP  = 4'hD;
   localparam logic [3:0] FN_OWN  = 4'hE;
   localparam logic [3:0] FN_ROR4 = 4'hF;

   // OP_JUMP, bits 11:9
   localparam logic [2:0] JUMP_ALWAYS  = 3'd0;
   localparam logic [2:0] JUMP_Z       = 3'd1;
   localparam logic [2:0] JUMP_NOT_Z   = 3'd2;
   localparam logic [2:0] JUMP_N       = 3'd3;
   localparam logic [2:0] JUMP_NOT_N   = 3'd4;
   localparam logic [2:0] JUMP_DUE     = 3'd5;
   localparam logic [2:0] JUMP_NOT_DUE = 3'd6;
   localparam logic [2:0] JUMP_REG     = 3'd7;
   // verilator lint_on UNUSEDPARAM

   // OP_TIME, bits 8:7
   localparam logic [1:0] TIME_WAITT = 2'd0;
   localparam logic [1:0] TIME_SYNC  = 2'd1;
   localparam logic [1:0] TIME_AT    = 2'd2;

   // A deadline older than this many clocks is stale (spec, section 4)
   localparam logic [15:0] STALE_AGE = 16'h7FFC;

   // Registers with a special use
   localparam logic [2:0] REG_OSR = 3'd6;          // shift out. As a base of ld and st: page of the thread
   localparam logic [2:0] REG_ISR = 3'd7;          // shift in. As a base of ld and st: short addresses

   // Map of a cluster: address bits 11:8
   localparam logic [3:0] PAGE_LU0 = 4'h4;
   localparam logic [3:0] PAGE_LU1 = 4'h5;
   localparam logic [3:0] PAGE_SYS = 4'h6;
   localparam logic [1:0] SPACE_DATA = 2'b00;      // address bits 11:10
   localparam logic [1:0] SPACE_PROG = 2'b10;

   // System registers, offset in PAGE_SYS
   localparam logic [7:0] SYS_RUN    = 8'h00;
   localparam logic [7:0] SYS_GROUP  = 8'h01;
   localparam logic [7:0] SYS_MEMGRP = 8'h02;
   localparam logic [7:0] SYS_IRQEN  = 8'h03;
   localparam logic [7:0] SYS_FLAGS  = 8'h04;
   localparam logic [7:0] SYS_MAIL   = 8'h05;
   localparam logic [7:0] SYS_HEV    = 8'h06;
   localparam logic [7:0] SYS_ERR    = 8'h07;
   localparam logic [7:0] SYS_ERR2   = 8'h08;
   localparam logic [7:0] SYS_TIMEL  = 8'h09;
   localparam logic [7:0] SYS_TIMEH  = 8'h0A;
   localparam logic [7:0] SYS_PINS   = 8'h0B;
   localparam logic [7:0] SYS_PORT   = 8'h0C;
   localparam logic [7:0] SYS_PORTZ  = 8'h0D;
   localparam logic [7:0] SYS_PC0    = 8'h10;      // and the next three, for threads 1 to 3

   // Registers of a line unit, offset in its page
   localparam logic [7:0] LU_TXD   = 8'h00;
   localparam logic [7:0] LU_TXC   = 8'h01;
   localparam logic [7:0] LU_RXD   = 8'h02;
   localparam logic [7:0] LU_RXS   = 8'h03;
   localparam logic [7:0] LU_STAT  = 8'h04;
   localparam logic [7:0] LU_CTRL  = 8'h05;
   localparam logic [7:0] LU_DIV   = 8'h06;        // to write
   localparam logic [7:0] LU_CAP   = 8'h06;        // to read
   localparam logic [7:0] LU_SYNC  = 8'h07;
   localparam logic [7:0] LU_PSEL  = 8'h08;
   localparam logic [7:0] LU_CRCL  = 8'h09;
   localparam logic [7:0] LU_CRCH  = 8'h0A;
   localparam logic [7:0] LU_POLYL = 8'h0B;
   localparam logic [7:0] LU_POLYH = 8'h0C;
   localparam logic [7:0] LU_SEEDL = 8'h0D;
   localparam logic [7:0] LU_SEEDH = 8'h0E;
   localparam logic [7:0] LU_MID   = 8'h0F;
   localparam logic [7:0] LU_CFG   = 8'h40;        // first configuration word of the eFPGA

   // Registers of the chip, host address of cluster CHIP
   localparam logic [2:0]  CHIP       = 3'd7;
   localparam logic [11:0] CHIP_ID    = 12'h000;
   localparam logic [11:0] CHIP_SIZE  = 12'h001;
   localparam logic [11:0] CHIP_SUM   = 12'h002;
   localparam logic [11:0] CHIP_HERR  = 12'h003;
   localparam logic [11:0] CHIP_PIN0  = 12'h010;
   localparam logic [15:0] ID_VALUE   = 16'h5112;

   // Flags of a line unit, in this order from bit 0
   localparam int unsigned FLAG_TXE = 0;
   localparam int unsigned FLAG_RXF = 1;
   localparam int unsigned FLAG_EV0 = 2;
   localparam int unsigned FLAG_EV1 = 3;

   // Errors of a thread, in this order from bit 0
   localparam int unsigned ERR_LATE    = 0;
   localparam int unsigned ERR_LOST    = 1;
   localparam int unsigned ERR_DENY    = 2;
   localparam int unsigned ERR_ILLEGAL = 3;

   // Signals that enter the eFPGA of a line unit, and signals that leave it (spec, section 9)
   typedef struct packed {
      logic [3:0] tag;
      logic       rx_last;
      logic       rx_hunt;
      logic       crc_msb;
      logic       rx_end;
      logic       rx_mid;
      logic       tx_act;
      logic       tx_half;
      logic       tx_end;
      logic       tx_bit;
      logic [3:0] pin;
   } fab_in_t;

   typedef struct packed {
      logic       rx_cut;
      logic       crc_valid;
      logic       crc_bit;
      logic [1:0] ev;
      logic       restart;
      logic       tx_stall;
      logic       rx_valid;
      logic       rx_bit;
      logic [3:0] line;
   } fab_out_t;

   // Registers with fields. Each type has the bits of its register, from the highest that exists down to bit 0
   typedef struct packed {
      logic       more;                            // another word has to follow without a gap
      logic       half;                            // which half of the CRC
      logic       crc;                             // send the CRC instead of the data
      logic [3:0] tag;
      logic [3:0] bits;                            // bits of the word minus one
   } txc_t;

   typedef struct packed {
      logic       txsync;
      logic [3:0] rxnb;                            // bits of a received word minus one
      logic       faben;
      logic       align;
      logic       crcinv;
      logic       crcsync;
      logic       hunt;
      logic       msb;
      logic       rxen;
      logic       txen;
   } lu_ctrl_t;

   typedef struct packed {
      logic       invert;
      logic [1:0] mode;                            // who decides the enable: one of EN_*
      logic [2:0] line;                            // {line unit, line}
      logic       source;                          // 0 the threads, 1 a line
      logic       cluster;
      logic [1:0] group;
   } pin_cfg_t;

   localparam logic [1:0] EN_THREAD = 2'd0;
   localparam logic [1:0] EN_ALWAYS = 2'd1;
   localparam logic [1:0] EN_LINE   = 2'd2;        // the neighbour line
   localparam logic [1:0] EN_DRAIN  = 2'd3;        // open drain
   localparam int unsigned PIN_MODE   = 7;         // lower bit of the field `mode`
   localparam int unsigned PIN_LEVEL  = 10;        // bits of PINn that are not stored
   localparam int unsigned PIN_ENABLE = 11;

   // One access to the bus of a cluster
   typedef struct packed {
      logic              valid;
      logic              write;
      logic [ADDR_W-1:0] addr;
      logic [WORD_W-1:0] data;
   } bus_req_t;

   // Pin action of the thread in execution. Bits 14 and 15 are pins that do not exist: asking for them is an error.
   typedef struct packed {
      logic [15:0] mask;                           // pins that change
      logic [15:0] level;
      logic [15:0] enable;
   } act_now_t;

   // Kinds of signal
   typedef enum logic [1:0] {SIG_NONE = 2'd0, SIG_CLUSTER = 2'd1, SIG_HOST = 2'd2, SIG_OTHER = 2'd3} sig_kind_t;

endpackage
