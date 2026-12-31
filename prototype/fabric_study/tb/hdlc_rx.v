`timescale 1ns/1ps
module tb;
`include "common.vh"
`include "hdlc_ref.vh"
`include "hdlc_rx.vh"
   initial begin
      div = 60;  mid = 30;  sync_en = 1;  sync_pat = 8'h7E;  start;
      receive;
      finish("hdlc_rx");
   end
endmodule
