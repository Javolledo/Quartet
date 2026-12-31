// Shared by every testbench: clock, synchroniser, line unit, a queue of words to send, received bits, and a recorder of the lines.
// The block inside the line unit is the Verilog of the function, or the real block loaded with CFG_WORDS words of block.bit.
`ifndef CFG_WORDS
 `define CFG_WORDS 1
`endif
localparam real T = 16.666;                      // 60 MHz
localparam CFG = `CFG_WORDS;
reg clk = 0, rst_n = 1, run = 1;
always #(T/2) clk = ~clk;
reg  [3:0] pad = 0, m1 = 0, m2 = 0, tag = 0;     // level at the pins and its two-flop synchroniser. tag: TXC.tag
always @(posedge clk) begin m1 <= {pad[3] === 1'b1, pad[2] === 1'b1, pad[1] === 1'b1, pad[0] === 1'b1}; m2 <= m1; end   // a pin is 0 or 1, never x
wire [3:0] l;  reg [3:0] po = 0;                 // lines of the block, and the output flip-flop of the pin
reg  [3:0] idle = 0;  reg [1:0] own = 0;         // level of the pins until the block is on: only then it gets them, as the specification says
always @(posedge clk) begin own <= {own[0], run & rst_n}; po <= own[1] ? l : idle; end
reg  [11:0] div = 8, mid = 4;  reg [3:0] rx_nb = 15;
reg  msb = 0, rx_en = 0, sync_en = 0, txsync = 0;  reg [7:0] sync_pat = 0;
reg  [15:0] cfg_d = 0;  reg [CFG-1:0] cfg_we = 0;
reg  tx_wr = 0;  reg [15:0] tx_d = 0;  reg [3:0] tx_nb = 0;
wire ev_txe, ev_rxf;  wire [15:0] rx_q;  wire [3:0] rx_len;  wire [1:0] ev;  wire [31:0] crc;  reg crc_init = 1;
lu #(.CFG(CFG)) u_lu (.clk(clk), .rst_n(rst_n), .faben(run), .txen(run), .rxen(rx_en), .msb(msb), .hunt_en(sync_en), .align(1'b0), .txsync(txsync),
   .rxnb(rx_nb), .pin(m2), .div(div), .mid(mid), .sync(sync_pat), .txd_we(tx_wr), .txd(tx_d), .txc_bits(tx_nb), .txc_tag(tag),
   .cfg_d(cfg_d), .cfg_we(cfg_we), .line(l), .ev_txe(ev_txe), .ev_rxf(ev_rxf), .ev(ev), .rxd(rx_q), .rlen(rx_len),
   .crc_load(crc_init), .poly(32'h04C11DB7), .crc(crc));

// words to send: the next one is written as soon as the buffer is free, as a thread would do. Its tag stays in TXC after it
reg [23:0] wq [0:4095];  integer wi = 0, wo = 0;  reg pend = 0;   // pend: a word waits in the buffer
always @(posedge clk) begin
   tx_wr <= 0;
   if (ev_txe) pend <= 0;
   if (run && wi != wo && !tx_wr && (!pend || ev_txe)) begin
      {tx_nb, tag, tx_d} <= wq[wo]; tx_wr <= 1; pend <= 1; wo = wo + 1;
   end
end
task word(input [15:0] d, input integer bits, input [3:0] tag); begin wq[wi] = {bits[3:0] - 4'd1, tag, d}; wi = wi + 1; end endtask
// sends n bits of the array d, 16 per word
reg d [0:8191];  integer nd = 0;
task put(input b); begin d[nd] = b; nd = nd + 1; end endtask
task put_random(input integer n); begin repeat (n) put($urandom); end endtask
task send(input integer from, input integer n, input [3:0] tag);
   integer i, j, b;  reg [15:0] w;
   for (i = 0; i < n; i = i + 16) begin
      b = (n - i > 16) ? 16 : n - i;  w = 0;
      for (j = 0; j < b; j = j + 1) w[msb ? b - 1 - j : j] = d[from + i + j];
      word(w, b, tag);
   end
endtask
task sent; begin wait (wi == wo); @(posedge clk); wait (!pend && !tx_wr); wait (!u_lu.tact); end endtask

// received bits in the order of the line, and how many times each event came
reg got [0:8191];  integer at [0:1023];  integer ng = 0, gw = 0, ne0 = 0, ne1 = 0;  reg [1:0] ev_q = 0;
always @(posedge clk) begin : p_rx
   integer j;
   if (ev_rxf) begin
      at[gw] = ng;
      for (j = 0; j <= rx_len; j = j + 1) begin got[ng] = msb ? rx_q[rx_len - j] : rx_q[j]; ng = ng + 1; end
      gw = gw + 1;
   end
   if (run) begin ne0 = ne0 + (ev[0] & ~ev_q[0]); ne1 = ne1 + (ev[1] & ~ev_q[1]); end
   ev_q <= ev;
end

// records the lines n times, every p clocks. The first sample is lat clocks after the first clock of the first bit
reg [3:0] rec [0:16383];
task record(input integer n, input integer p, input integer lat);
   integer i;
   begin
      if (!u_lu.tact) @(posedge u_lu.tact);
      repeat (lat + 2) @(negedge clk);
      for (i = 0; i < n; i = i + 1) begin rec[i] = l; repeat (p) @(negedge clk); end
   end
endtask

integer checks = 0, fails = 0;
task check(input ok, input [8*40-1:0] what);
   begin
      checks = checks + 1;
      if (ok !== 1'b1) begin fails = fails + 1; if (fails < 4) $display("  wrong: %0s (check %0d, %0t)", what, checks, $time); end
   end
endtask
// compares n received bits with the array d from a position
task check_got(input integer from, input integer n, input [8*40-1:0] what);
   integer i, bad;
   begin
      bad = 0;
      for (i = 0; i < n; i = i + 1) if (got[i] !== d[from + i]) bad = bad + 1;
      check(ng >= n && bad == 0, what);
   end
endtask
task start;                                      // resets, loads the configuration while the block is held, and lets it run
   reg [15:0] c [0:CFG-1];  integer i;
   begin
      #1 rst_n = 0; run = 0;  repeat (4) @(posedge clk);  #1 rst_n = 1;
      if (CFG > 1) begin
         $readmemh("block.bit", c);
         for (i = 0; i < CFG; i = i + 1) begin
            @(posedge clk) #1 cfg_d = c[i]; cfg_we = 1'b1 << i;
            @(posedge clk) #1 cfg_we = 0;
         end
      end
      repeat (3) @(posedge clk);  #1 run = 1; crc_init = 0;
      repeat (6) @(posedge clk);  #1 rx_en = 1;
      ne0 = 0; ne1 = 0;
   end
endtask
task finish(input [8*40-1:0] name);
   begin
      if (checks > 0 && fails == 0) $display("PASS %0s: %0d checks", name, checks);
      else                          $display("FAIL %0s: %0d of %0d checks", name, fails, checks);
      $finish;
   end
endtask
initial begin #1_500_000 $display("FAIL: the test did not end"); $finish; end
