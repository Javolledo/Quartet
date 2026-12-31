// Alternate lu_fabric. CFG0 selects a protocol. CFG1..3 set random XOR and register masks.
module lu_fabric #(parameter int unsigned N_LUT=16, N_CFG=39) (
    input logic clk, rst_n, en_i,
    input quartet_pkg::fab_in_t in_i,
    output quartet_pkg::fab_out_t out_o,
    input logic [N_CFG-1:0] cfg_we_i,
    input logic [15:0] cfg_data_i
);
    logic [12:0] cfg[4];
    logic [1:0] prev;
    logic [12:0] q, d, mix;
    logic rise;
    wire [16:0] x=in_i;
    assign rise=in_i.pin[1] && !prev[1];
    assign mix=x[12:0]^x[16:4]^cfg[1]^{q[9:0],q[12:10]};
    always_comb begin
        out_o='0;
        d='0;
        if(en_i) begin
            case(cfg[0][2:0])
                0: out_o='0;
                1: begin
                    d[1:0]={q[0],in_i.tx_act && in_i.tx_half};
                    out_o.line[1:0]={in_i.tx_act && !in_i.tx_half,in_i.tx_bit};
                    out_o.rx_valid=q[1] && !q[0];
                    out_o.rx_bit=in_i.pin[0];
                end
                2: begin
                    out_o.line[0]=in_i.tx_bit;
                    out_o.restart=rise;
                    out_o.tx_stall=in_i.pin[2];
                    out_o.rx_cut=in_i.pin[3];
                    out_o.ev[0]=in_i.pin[3];
                    out_o.rx_bit=in_i.pin[0];
                    out_o.crc_bit=in_i.pin[0];
                    out_o.rx_valid=in_i.rx_mid;
                    out_o.crc_valid=in_i.rx_mid;
                end
                3: begin
                    out_o.line[0]=in_i.tx_bit;
                    out_o.rx_bit=in_i.pin[0];
                    out_o.rx_valid=rise;
                    out_o.restart=in_i.pin[2];
                    out_o.ev={in_i.pin[3],rise};
                end
                default: begin
                    d=(cfg[2]&mix)|(~cfg[2]&q);
                    out_o=(cfg[3]&mix)|(~cfg[3]&q);
                end
            endcase
        end
    end
    always_ff @(posedge clk or negedge rst_n) begin
        if(!rst_n) begin
            prev<='0;
            q<='0;
            for(int k=0;k<4;k++) cfg[k]<='0;
        end else begin
            prev<=in_i.pin[1:0];
            q<=d;
            for(int k=0;k<4;k++) if(cfg_we_i[k]) cfg[k]<=cfg_data_i[12:0];
        end
    end
endmodule
