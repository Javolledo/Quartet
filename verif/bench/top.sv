`timescale 1ns/1ps
module bench;
    // 0..18 for protocol pins, then CS, SCK, MOSI, IRQ, MISO.
    wires #(.WIRES(24), .DEVICES(18)) bus();
    reg [94:0] routes;
    wire [23:0] levels;
    wire [12:0] sense;
    wire [13:0] drive, enable;
    wire irq, miso;
    for (genvar n=0; n<13; n=n+1)
        assign sense[n] = levels[routes[5*n+:5]];
    for (genvar i=0; i<24; i=i+1) begin
        assign levels[i] = bus.pin[i].w;
        // Slots 0..3 are free for independent devices, 4..17 are chip drivers.
        if (i<19) begin
            for (genvar p=0; p<14; p=p+1) begin
                localparam integer IDX = p<8 ? p : p+5;
                always @* begin
                    bus.pin[i].dev[4+p].out = drive[p];
                    bus.pin[i].dev[4+p].en = routes[5*IDX+:5]==i && (p>=8 || enable[p]);
                end
            end
        end
    end
    always @* begin
        bus.pin[22].dev[4].en = 1;
        bus.pin[22].dev[4].out = irq;
        bus.pin[23].dev[4].en = 1;
        bus.pin[23].dev[4].out = miso;
    end
`ifdef HARDWARE
`ifdef USER_SLOTS
    `include "slots.svh"
`endif
    reg clk = 0, rst_n = 0;
`ifdef CHECK_X
    // Include data on released pins. Check the tile outputs, before the
    // device library turns an undriven wire into a pull-up or pull-down.
    // MISO is checked by the host in the bits that it reads: the chip also reads one word ahead, that may be unknown.
    always @(rst_n or drive or enable or irq)
        if (rst_n === 1'b1 && ^{drive,enable,irq} === 1'bx)
            $fatal(1,"unknown output after reset: drive=%b enable=%b irq=%b",drive,enable,irq);
`endif
    reg [63:0] edges = 0;
    always @(posedge clk) edges <= edges + 1;
    real period_ps = 0;
    real start, period;
    initial begin
        wait(period_ps>0);
        // Each edge from the start of this period, not from the last edge: the error of a sum of millions of terms would
        // reach picoseconds. A new Chip can bring another period.
        forever begin
            start = $realtime;
            period = period_ps;
            for (longint n=1; period==period_ps; n=n+1)
                #(start + n*period/2000.0 - $realtime) clk = !clk;
        end
    end
    wire [7:0] uo; wire [7:0] ui = {sense[12:8],levels[21:19]};
    assign {drive[13:10],miso,irq,drive[9:8]} = uo;
    assign enable[13:8] = 6'h3f;
`ifdef N_CLUSTER
    tt_um_javolledo_quartet #(.N_CLUSTER(`N_CLUSTER)) chip (
`else
    tt_um_javolledo_quartet chip (
`endif
`ifdef POWER_FIXTURE
        .VPWR(1'b1), .VGND(1'b0),
`endif
        .ui_in(ui), .uo_out(uo), .uio_in(sense[7:0]), .uio_out(drive[7:0]),
        .uio_oe(enable[7:0]), .ena(1'b1), .clk(clk), .rst_n(rst_n)
    );
`else
    reg [32:0] result = 0;
    assign drive = result[13:0];
    assign enable = result[29:16];
    assign irq = result[32];
    assign miso = 0;
`endif
endmodule
