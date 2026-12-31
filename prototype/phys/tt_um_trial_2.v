`default_nettype none
module tt_um_trial_2 (
   input  wire [7:0] ui_in,  output wire [7:0] uo_out,
   input  wire [7:0] uio_in, output wire [7:0] uio_out, output wire [7:0] uio_oe,
   input  wire       ena, input wire clk, input wire rst_n
);
   trial_core #(.CLUSTERS(2)) core (.ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe), .clk(clk), .rst_n(rst_n));
   wire _unused = &{ena, 1'b0};
endmodule
