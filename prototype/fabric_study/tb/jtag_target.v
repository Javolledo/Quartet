// The TAP against a reference model written as a table of next states, with 4000 random values of TMS, and then a scan of data.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   // order: TLR RTI SELD CAD SHD EX1D PAD EX2D UPD SELI CAI SHI EX1I PAI EX2I UPI
   integer st = 0, i, k, bad = 0, badl = 0, nu = 0, nc = 0, ncheck = 0, sh = 0;
   function integer nxt(input integer s, input m);
      case (s) 0: nxt = m ? 0 : 1; 1: nxt = m ? 2 : 1; 2: nxt = m ? 9 : 3; 3, 4: nxt = m ? 5 : 4; 5: nxt = m ? 8 : 6; 6: nxt = m ? 7 : 6;
         7: nxt = m ? 8 : 4; 8, 15: nxt = m ? 2 : 1; 9: nxt = m ? 0 : 10; 10, 11: nxt = m ? 12 : 11; 12: nxt = m ? 15 : 13;
         13: nxt = m ? 14 : 13; default: nxt = m ? 15 : 11; endcase
   endfunction
   reg [7:0] exp_q [0:4095];
   task clock(input m, input di);
      begin
         pad[2:1] = {m, di};  #110;
         if (po[1] !== (st == 4 || st == 11)) bad = bad + 1;
         if (po[2] !== (st >= 10 || st <= 1)) badl = badl + 1;
         pad[0] = 1;  if (st == 4 || st == 11) begin d[sh] = di; sh = sh + 1; end
         st = nxt(st, m);  #110;
         if (st == 8 || st == 15) nu = nu + 1;  if (st == 3 || st == 10) nc = nc + 1;
         pad[0] = 0;
      end
   endtask
   reg [15:0] out;
   initial begin
      div = 1;  mid = 0;  rx_nb = 0;  start;
      repeat (2000) clock($urandom, $urandom);
      #200 check(bad == 0, "shift states");  check(badl == 0, "instruction states");  check(ne0 == nu, "updates");  check(ne1 == nc, "captures");
      check_got(0, sh, "bits shifted in");  check(ng == sh, "number of bits");
      repeat (5) clock(1, 0);  clock(0, 0);  clock(1, 0);  clock(0, 0);
      word(16'h9D2C, 16, 0);  #200 clock(0, 0);  out = 0;
      for (i = 0; i < 16; i = i + 1) begin #100 out[i] = po[0]; clock(i == 15, 0); end
      check(out == 16'h9D2C, "bits shifted out");
      finish("jtag_target");
   end
endmodule
