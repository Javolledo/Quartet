// Feasibility model of the host port: SPI mode 0 target, sampled with the chip clock.
// First word: {write, 3'b0, address[11:0]}. Then any number of data words, the address counts up.
// A read returns one dummy word first, so the memory has a whole word time to answer.
// A request waits for a free memory slot: the threads never wait for the host. A request that is still waiting is never
// changed. If the next one arrives meanwhile, that one is dropped and err stays set.
module host #(parameter AW = 12) (
   input clk, rst_n,
   input sck, cs_n, mosi,  output reg miso,
   output reg req, we,  output reg [AW-1:0] addr,  output reg [15:0] wdata,
   input gnt,  input [15:0] rdata,              // rdata is valid the clock after gnt
   output reg err
);
   reg [2:0] sk;  reg [1:0] cs, mo;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin sk <= 0; cs <= 3; mo <= 0; end
      else        begin sk <= {sk[1:0], sck}; cs <= {cs[0], cs_n}; mo <= {mo[0], mosi}; end
   wire rise = (sk[2:1] == 2'b01), fall = (sk[2:1] == 2'b10);

   reg [14:0] sh;  reg [15:0] so, rbuf;  reg [AW-1:0] next;  reg [3:0] cnt;  reg cmd, wr, got, last;
   wire [15:0] word = {sh, mo[1]};
   wire put = !cs[1] && rise && cnt == 15 && !cmd && wr;       // a data word has arrived
   wire get = !cs[1] && fall && last && !wr;                   // asks for the next word once the buffer is free
   wire busy = req && !gnt;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         sh <= 0; so <= 0; rbuf <= 0; next <= 0; cnt <= 0; cmd <= 0; wr <= 0; got <= 0; last <= 0;
         miso <= 0; req <= 0; we <= 0; addr <= 0; wdata <= 0; err <= 0;
      end else begin
         got <= gnt & !we;
         if (got) rbuf <= rdata;
         if (gnt) req <= 0;
         if (put || get) begin
            next <= next + 1'b1;
            if (busy) err <= 1;
            else      begin req <= 1; we <= put; addr <= next; if (put) wdata <= word; end
         end
         if (cs[1]) begin cnt <= 0; cmd <= 1; last <= 0; end
         else if (rise) begin
            sh <= word[14:0]; cnt <= cnt + 4'd1; last <= (cnt == 15);
            if (cnt == 15) begin cmd <= 0; if (cmd) begin wr <= word[15]; next <= word[AW-1:0]; end end
         end else if (fall) {miso, so} <= last ? {rbuf, 1'b0} : {so, 1'b0};
      end
endmodule
