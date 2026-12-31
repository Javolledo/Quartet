// Reference HDLC framing: puts flag, stuffed data, flag into st[0..ns-1]
integer ns = 0;  reg st [0:4095];
task raw(input b); begin st[ns] = b; ns = ns + 1; end endtask
task flag; integer q; begin raw(0); for (q = 0; q < 6; q = q + 1) raw(1); raw(0); end endtask
task stuffed(input integer from, input integer len);
   integer q, ones;
   begin
      ones = 0;
      for (q = 0; q < len; q = q + 1) begin
         raw(d[from + q]);  ones = d[from + q] ? ones + 1 : 0;
         if (ones == 5) begin raw(0); ones = 0; end
      end
   end
endtask
