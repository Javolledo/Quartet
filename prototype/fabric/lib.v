// Inputs that the line unit offers to a program of the LUT block.
`define FABRIC_INPUTS \
   input clk, rst_n, \
   input [3:0] pin,                             /* pins, after the synchroniser */ \
   input tx_bit, tx_end, tx_half, tx_act,       /* bit to send, last clock of the bit, first half, shifter busy */ \
   input rx_mid, rx_end,                        /* middle and end of the receive bit timer */ \
   input crc_msb,                               /* top bit of the CRC register */ \
   input [3:0] vpin                             /* four bits written by the thread */
