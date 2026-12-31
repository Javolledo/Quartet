// The four modes, with a controller at 3 MHz. A transfer cut in the middle must not shift the next one.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   integer i, m, bad;  reg cpol, cpha;
   task xfer(input integer n);                  // sends d[200+i], and checks that d[i] comes back
      for (i = 0; i < n; i = i + 1) begin
         if (!cpha) begin pad[1] = d[200+i]; #165 pad[0] = ~cpol; if (po[0] !== d[i]) bad = bad + 1; #165 pad[0] = cpol; end
         else begin pad[0] = ~cpol; pad[1] = d[200+i]; #165 pad[0] = cpol; if (po[0] !== d[i]) bad = bad + 1; #165; end
      end
   endtask
   initial begin
      pad = 4'b0100;  div = 1;  mid = 0;  msb = 1;  start;
      for (m = 0; m < 4; m = m + 1) begin
         {cpha, cpol} = m;  tag = m;  pad[0] = cpol;  bad = 0;  nd = 0;  put_random(400);  #300;
         check(po[1] === 0, "output released");
         pad[2] = 0;  #300;  pad[0] = ~cpol; #165 pad[0] = cpol; #165 pad[0] = ~cpol; #165 pad[0] = cpol;  #300 pad[2] = 1;  // cut
         #300 ng = 0;  send(0, 64, m);  #300 pad[2] = 0;  #300 check(po[1] === 1, "output driven");
         xfer(64);  #200 pad[2] = 1;  #300;
         check(bad == 0, "bits sent");  check_got(200, 64, "bits received");
      end
      finish("spi_target4");
   end
endmodule
