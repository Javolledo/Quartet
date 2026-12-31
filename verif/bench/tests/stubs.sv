// Port fixtures for the top-level pin test only. Return a known serial bit
// stream to distinguish sampling phase and dummy words.
package quartet_pkg;
    parameter N_IN=13, N_OUT=14;
endpackage
module input_sync #(parameter W=16, RESET_LEVEL=1)
    (input clk,rst_n,input [W-1:0] pin_i,output reg [W-1:0] level_o);
    reg [W-1:0] a;
    always @(posedge clk) begin
        a <= rst_n ? pin_i : RESET_LEVEL;
        level_o <= rst_n ? a : RESET_LEVEL;
    end
endmodule
module reset_sync(input clk,rst_n,output rst_n_o);
    assign rst_n_o=rst_n;
endmodule
module core(input clk,rst_n,host_cs_n_i,host_sck_i,host_mosi_i,
            output host_miso_o,host_irq_o,input [12:0] pin_i,
            output [13:0] pin_level_o,pin_enable_o);
    reg last;
    reg [5:0] count;
    reg [31:0] serial;
    always @(posedge clk) begin
        last <= host_sck_i;
        if (!rst_n || host_cs_n_i) begin
            count <= 0;
            serial <= 32'hb60d7a93;
        end else if (!last && host_sck_i) begin
            count <= count+1;
            if (count >= 32) serial <= serial<<1;
        end
    end
    assign host_miso_o = count >= 32 && serial[31];
    assign host_irq_o = 0;
    assign pin_level_o = 0;
    assign pin_enable_o = 0;
endmodule
