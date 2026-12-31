// JTAG controller against a TAP with a 32-bit identification register and a bypass of the data that goes in.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer st = 0, i, bad = 0, n = 0;  reg [31:0] dr, id = 32'h4BA00477, upd = 0;  reg tdo = 0;
   function integer nxt(input integer s, input m);
      case (s) 0: nxt = m ? 0 : 1; 1: nxt = m ? 2 : 1; 2: nxt = m ? 9 : 3; 3, 4: nxt = m ? 5 : 4; 5: nxt = m ? 8 : 6; 6: nxt = m ? 7 : 6;
         7: nxt = m ? 8 : 4; 8, 15: nxt = m ? 2 : 1; 9: nxt = m ? 0 : 10; 10, 11: nxt = m ? 12 : 11; 12: nxt = m ? 15 : 13;
         13: nxt = m ? 14 : 13; default: nxt = m ? 15 : 11; endcase
   endfunction
   always @(posedge po[0]) begin
      if (st == 3) dr = id;
      if (st == 4) dr = {po[2], dr[31:1]};
      if (st == 8) upd = dr;
      st = nxt(st, po[1]);
   end
   always @(negedge po[0]) begin if (st == 8) upd = dr; #10 pad[0] = dr[0]; end
   integer late = 0;  always @(po[2:1]) if (po[0] && own[1]) late = late + 1;   // TMS and TDI only change while TCK is low
   reg [31:0] in, w;
   initial begin
      div = 8;  mid = 4;  start;  w = $urandom;
      word(16'b0010_11111, 9, 1);               // five ones, idle, select, capture, and into shift
      word(w[15:0], 16, 0);  word(w[30:16], 15, 0);  word(w[31], 1, 2);   // the last bit leaves the shift state
      word(16'b01, 2, 1);
      #100 sent;  #300;
      for (i = 0; i < 32; i = i + 1) in[i] = got[i];
      check(ng == 32 && in == id, "identification read");  check(upd == w, "data written");  check(st == 1, "back in idle");  check(late == 0, "changes at the falling edge");
      finish("jtag_ctrl");
   end
endmodule
