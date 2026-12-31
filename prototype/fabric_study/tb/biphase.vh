// Two edges per bit at most. CODE 0: biphase mark, 1: FM0, 2: differential Manchester. Reference by counting edges.
integer i, bad;  reg lv, p0;  real hb;
task half(input toggle); begin if (toggle) lv = ~lv; pad[0] = lv; #(hb - 10 + $urandom_range(0, 20)); end endtask
task bits(input b); begin half(CODE == 2 ? ~b : 1'b1); half(CODE == 0 ? b : CODE == 1 ? ~b : 1'b1); end endtask
task go(input [8*8-1:0] name);
   begin
      div = 16;  mid = 8;  start;
      lv = 0;  put_random(160);
      fork record(320, 8, 5); send(0, 160, 0); join
      bad = 0;  p0 = 0;
      for (i = 0; i < 320; i = i + 1) begin
         if (rec[i][1] !== 1 || (rec[i][0] ^ p0) !== (i[0] ? (CODE == 0 ? d[i/2] : CODE == 1 ? ~d[i/2] : 1'b1) : (CODE == 2 ? ~d[i/2] : 1'b1))) bad = bad + 1;
         p0 = rec[i][0];
      end
      check(bad == 0, "line code");
      sent;  repeat (5) @(posedge clk);  check(l[1:0] == 0, "quiet line");
      for (hb = 528.0; hb < 541.0; hb = hb + 11.0) begin   // a receiver at 64 clocks per bit, sender 1 % off
         div = 80;  mid = 48;  nd = 0;  rx_en = 0;  sync_en = 1;  sync_pat = 8'hD5;  ng = 0;  #100 rx_en = 1;
         repeat (4) put(CODE == 0 ? 1'b0 : 1'b1); // bits with a single edge give the phase
         for (i = 0; i < 15; i = i + 1) put(~i[0]);  put(1);  put_random(160);
         ne0 = 0;
         for (i = 0; i < nd; i = i + 1) bits(d[i]);
         check(ne0 == 0, "no violation in the data");  half(1);  #3000;
         check_got(nd - 160, 160, "bits received");  check(ne0 >= 1, "event of a quiet line");
      end
      finish(name);
   end
endtask
