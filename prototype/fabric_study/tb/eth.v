// Manchester against its definition: 1 = low then high. The receiver gets edges that move by up to 9 ns.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, bad;  reg [31:0] c, r;
   initial begin
      div = 6;  mid = 3;  sync_en = 1;  sync_pat = 8'hD5;  start;
      for (i = 0; i < 62; i = i + 1) put(~i[0]);
      put(1); put(1);  put_random(320);
      fork
         record(2*nd, 3, 1);
         begin send(0, 64, 0); send(64, 320, 1); sent; c = crc; end
         begin                                  // the same frame from another sender, after the synchroniser delay
            #2003;
            for (i = 0; i < nd; i = i + 1) begin
               #1 pad[0] = ~d[i];  #(49 + $urandom_range(0, 8)) pad[0] = d[i];  #(50 - 9 + $urandom_range(0, 8));
            end
         end
      join
      bad = 0;  for (i = 0; i < 2*nd; i = i + 1) if (rec[i][1:0] !== {1'b1, d[i/2] ^ ~i[0]}) bad = bad + 1;
      check(bad == 0, "line code");
      r = 32'hffffffff;  for (i = 64; i < nd; i = i + 1) r = {r[30:0], 1'b0} ^ ((r[31] ^ d[i]) ? 32'h04C11DB7 : 0);
      check(r === c, "CRC of the bits sent");
      sent;  repeat (40) @(posedge clk);
      check(l[1:0] == 0, "quiet line");
      // reception alone, so the CRC follows the received bits
      rx_en = 0; crc_init = 1; ng = 0; ne0 = 0; repeat (5) @(posedge clk); rx_en = 1; crc_init = 0;
      for (i = 0; i < nd; i = i + 1) begin
         if (i == 64) begin crc_init = 1; #20 crc_init = 0; #30; end else #50;
         pad[0] = d[i];  #50 pad[0] = (i + 1 < nd) ? ~d[i+1] : d[i];
      end
      #600 check_got(64, 320, "bits received");
      check(ne0 >= 1, "event of a quiet line");
      finish("eth");
   end
endmodule
