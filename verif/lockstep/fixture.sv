// The testbench has one clock of feedback delay. Put that same register at the
// input of the DUT so Verilator only evaluates its fanout once per rising edge.
module fixture #(parameter int unsigned N_CLUSTER=2) (
    input logic clk, rst_n, host_cs_n_i, host_sck_i, host_mosi_i,
    output logic host_miso_o, host_irq_o,
    input logic [12:0] pin_i,
    output logic [13:0] pin_level_o, pin_enable_o
);
    logic [12:0] sample;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) sample <= '0;
        else sample <= pin_i;
    end
    core #(.N_CLUSTER(N_CLUSTER)) dut (.pin_i(sample), .*);
endmodule
