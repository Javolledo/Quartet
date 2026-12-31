// Receives frames of 1 or 2 % clock error, then an abort.
task receive;
   integer i, r;  real bt;
   begin
      for (r = 0; r < 2; r = r + 1) begin
         rx_en = 0;  #200 ng = 0;  ne0 = 0;  ne1 = 0;  rx_en = 1;  nd = 0;  ns = 0;  bt = r ? 1010.0 : 990.0;
         put_random(64);  repeat (16) put(1);  put_random(48);
         flag;  stuffed(0, 128);  flag;
         for (i = 0; i < ns; i = i + 1) begin pad[0] = st[i]; #(bt - 20 + $urandom_range(0, 40)); end
         pad[0] = 1;  #1000 check(ne0 == 2 && ne1 == 0, "two flags");
         check_got(0, 128, "data received");
         #(9000) check(ne1 >= 1, "idle line is an abort");  pad[0] = 0;  #3000;
      end
   end
endtask
