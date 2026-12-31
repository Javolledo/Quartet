// Equivalence by simulation: fabric_qf (bits and multiplexers hand-drawn) and fabric_hyb (bits only) against
// fabric (prototype RTL), with the same random bitstreams and inputs.
`timescale 1ns/10ps
module tb;
   reg clk = 0, rst_n = 0, cfg_ok = 0;
   reg [15:0] x = 0, cfg_d = 0;
   reg [34:0] cfg_we = 0;
   wire [11:0] s_ref, s_qf, s_hyb;
   fabric    gold (.clk(clk), .rst_n(rst_n), .x(x), .s(s_ref), .cfg_d(cfg_d), .cfg_we(cfg_we));
   fabric_hyb hyb (.clk(clk), .rst_n(rst_n), .x(x), .s(s_hyb), .cfg_d(cfg_d), .cfg_we(cfg_we));
   fabric_qf dut (.clk(clk), .rst_n(rst_n), .x(x), .s(s_qf), .cfg_d(cfg_d), .cfg_we(cfg_we), .cfg_ok(cfg_ok));
   always #10 clk = ~clk;
   integer n, w, errors = 0, checks = 0, toggles = 0;
   reg [11:0] last;
   initial begin
      // before any write the bits are X in the model: the outputs must be 0 all the same
      #5 if (s_qf !== 12'b0) begin errors = errors + 1; $display("outputs not held at 0 before configuration: %b", s_qf); end
      for (n = 0; n < 40; n = n + 1) begin
         // the registers stay in reset while the block is configured: with unknown bits they would load unknowns
         cfg_ok = 0; rst_n = 0;
         for (w = 0; w < 35; w = w + 1) begin          // one word per cycle, write enable high across a rising edge
            @(negedge clk); cfg_d = $random; cfg_we = 35'b1 << w;
            @(negedge clk); cfg_we = 0;
         end
         cfg_ok = 1; rst_n = 1;
         for (w = 0; w < 200; w = w + 1) begin
            @(negedge clk); x = $random;
            #9 checks = checks + 1;
            if (s_ref !== s_qf || s_ref !== s_hyb) begin
               errors = errors + 1;
               if (errors < 10) $display("mismatch ref %b qf %b hyb %b at %0t", s_ref, s_qf, s_hyb, $time);
            end
            if (s_ref !== last) toggles = toggles + 1;
            last = s_ref;
         end
      end
      $display("%0d checks, %0d output changes, %0d errors", checks, toggles, errors);
      if (errors == 0 && toggles > 1000) $display("EQUIVALENCE PASS"); else $display("EQUIVALENCE FAIL");
      $finish;
   end
endmodule
