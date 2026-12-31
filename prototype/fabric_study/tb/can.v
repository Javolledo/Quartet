// CAN bus with an independent node: frames in both directions, arbitration lost, stuff error, clocks 1 % apart and edges that move.
`timescale 1ns/1ps
module tb;
`include "common.vh"
   localparam real B = 1000.0;                  // 1 Mbit/s
   reg node = 1;  wire bus = po[0] & node;
   always @(bus) pad[0] <= #40 bus;             // transceiver
   integer i, n, k, bad, r, ns;  reg pv;  reg st [0:1023], seen [0:1023];  real bt;
   task stuff(input integer len);               // reference stuffing of d[0..len-1] into st
      begin
         ns = 0;  k = 0;  pv = 1;
         for (i = 0; i < len; i = i + 1) begin
            st[ns] = d[i];  ns = ns + 1;  k = (d[i] == pv && i > 0) ? k + 1 : 1;  pv = d[i];
            if (k == 5) begin st[ns] = ~pv; ns = ns + 1; pv = ~pv; k = 1; end
         end
      end
   endtask
   initial begin
      pad = 1;  txsync = 1;  div = 60;  mid = 44;  msb = 1;  idle = 1;  start;
      // our frame: start bit, runs that need stuffing, and the delimiter, which is part of the stuffed word but is not received
      put(0);  put_random(40);  repeat (12) put(0);  repeat (11) put(1);  put_random(48);  put(1);
      stuff(nd);  #3000 tag = 1;  #3000;
      send(0, nd, 1);  word(16'hffff, 9, 4'd0);
      @(negedge bus);  #(B/2);
      bad = 0;  for (n = 0; n < ns; n = n + 1) begin if (bus !== st[n]) bad = bad + 1; #(B); end
      check(ns > nd + 3 && bad == 0, "frame sent");
      tag = 0;  sent;  #6000 check_got(0, 112, "own frame heard");  check(ne1 == 0 && ne0 == 0, "no error, no arbitration lost");
      // frames from the node, faster and slower
      for (r = 0; r < 4; r = r + 1) begin
         bt = r[0] ? 1007.0 : 993.0;  rx_en = 0;  #200 ng = 0;  rx_en = 1;  nd = 0;
         put(0);  repeat (7) put(r[1]);  put_random(40);  repeat (9) put(~r[1]);  put_random(71);  stuff(nd);
         #2000 tag = 1;  #(3000 + 77*r);
         for (n = 0; n < ns; n = n + 1) begin node = st[n]; #(bt - 30 + $urandom_range(0, 60)); end
         node = 1;  tag = 0;  #12000 check_got(0, 128, "frame received");
      end
      check(ne1 == 0, "no stuff error");
      // arbitration: both start together, the node wins at bit 7. Our transmitter must leave the bus at once
      rx_en = 0;  #200 ng = 0;  rx_en = 1;  nd = 0;  ne0 = 0;
      put(0); put(1); put(0); put(1); put(1); put(0); put(1); put(1); put(0); put(1); put(0); put(0); put(1); put(0); put(1); put(1);
      stuff(16);  st[7] = 0;  st[8] = 1;  #2000 tag = 1;  #3000;
      send(0, 16, 1);  @(negedge bus);
      for (n = 0; n < 16; n = n + 1) begin node = st[n]; #(B/2) seen[n] = bus; #(B/2); end
      bad = 0;  for (n = 0; n < 16; n = n + 1) if (seen[n] !== st[n]) bad = bad + 1;
      node = 1;  check(bad == 0, "bus of the winner");  check(ne0 == 1, "arbitration lost");
      sent;  tag = 0;
      // six equal bits
      #9000 tag = 1;  ne1 = 0;  #3000 node = 0;  #(6.5*B) node = 1;  #3000 check(ne1 >= 1, "stuff error");
      finish("can");
   end
endmodule
