// Puts src/lu_fabric.sv in the place of the block of this study, so that its testbenches run on the RTL of the chip.
module lu_block #(parameter CFG = 39) (input clk, rst_n, en, input [16:0] x, output [13:0] s, input [15:0] cfg_d, input [CFG-1:0] cfg_we);
   wire [12:0] out;
   lu_fabric #(.N_LUT(16), .N_CFG(CFG)) u_fabric (.clk(clk), .rst_n(rst_n), .en_i(en), .in_i(x), .out_o(out), .cfg_we_i(cfg_we), .cfg_data_i(cfg_d));
   assign s = {1'b0, out};
endmodule
