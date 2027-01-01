// Port fixture only. Exercises the power-pin form of the gate wrapper.
module tt_um_javolledo_quartet(input VPWR, VGND, input [7:0] ui_in, uio_in,
                     output [7:0] uo_out, uio_out, uio_oe, input ena, clk, rst_n);
    reg [5:0] count;
    reg [31:0] serial;
    always @(posedge ui_in[1] or posedge ui_in[0])
        if (ui_in[0]) begin
            count <= 0;
            serial <= 32'hb60d7a93;
        end else begin
            count <= count+1;
            if (count >= 32) serial <= serial<<1;
        end
    assign uo_out = {4'b0, VPWR && !VGND && count >= 32 && serial[31], 3'b0};
    assign uio_out = 0;
    assign uio_oe = 0;
endmodule
