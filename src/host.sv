// ----------------------------------------------------------------------------
// Module    : host
// Purpose   : host port: the SPI, the access that each of its words asks for, and the registers of the whole chip
//             (spec, sections 7 and 12).
// Interface : req_o stays the same until gnt_i, or until a new command cancels it. Address and data of a request, and
//             of a write to the pin matrix, keep their value in the two clocks after they are served. The answer of a
//             read comes one clock after gnt_i.
// Latency   : miso_o changes at most four clocks after the rising edge of the SPI clock at the pin.
// ----------------------------------------------------------------------------
module host #(
   parameter int unsigned N_CLUSTER = 1,
   parameter int unsigned N_LUT     = 16
) (
   input  logic                      clk,
   input  logic                      rst_n,
   input  logic                      cs_n_i,       // the three inputs come from the synchronisers
   input  logic                      sck_i,
   input  logic                      mosi_i,
   output logic                      miso_o,
   output logic                      irq_o,
   // access to the clusters
   output quartet_pkg::bus_req_t     req_o,
   output logic [N_CLUSTER-1:0]      req_sel_o,    // cluster of the request, one hot
   input  logic [N_CLUSTER-1:0]      gnt_i,
   input  logic [N_CLUSTER-1:0][15:0] rdata_i,
   input  logic [N_CLUSTER-1:0]      irq_i,
   input  logic [N_CLUSTER-1:0]      irq_err_en_i, // IRQEN[8] of each cluster, for the errors of the host port itself
   // pin matrix
   output logic                      pin_we_o,
   output logic [3:0]                pin_addr_o,
   output logic [15:0]               pin_data_o
);

   logic [15:0] word, rdata, chip_rdata;
   logic        cmd, written, want, take;
   logic        chip_we, served, lost;
   logic [11:0] chip_raddr, waddr;
   logic [15:0] wdata;

   assign waddr      = req_o.addr;
   assign wdata      = req_o.data;
   assign pin_addr_o = waddr[3:0];
   assign pin_data_o = wdata;

   host_spi u_spi (
      .clk(clk),
      .rst_n(rst_n),
      .cs_n_i(cs_n_i),
      .sck_i(sck_i),
      .mosi_i(mosi_i),
      .miso_o(miso_o),
      .word_o(word),
      .cmd_o(cmd),
      .written_o(written),
      .want_o(want),
      .take_o(take),
      .rdata_i(rdata)
   );

   host_req #(
      .N_CLUSTER(N_CLUSTER)
   ) u_req (
      .clk(clk),
      .rst_n(rst_n),
      .word_i(word),
      .cmd_i(cmd),
      .written_i(written),
      .want_i(want),
      .take_i(take),
      .rdata_o(rdata),
      .req_o(req_o),
      .req_sel_o(req_sel_o),
      .gnt_i(gnt_i),
      .rdata_i(rdata_i),
      .chip_we_o(chip_we),
      .chip_raddr_o(chip_raddr),
      .chip_rdata_i(chip_rdata),
      .served_o(served),
      .lost_o(lost)
   );

   host_regs #(
      .N_CLUSTER(N_CLUSTER),
      .N_LUT(N_LUT)
   ) u_regs (
      .clk(clk),
      .rst_n(rst_n),
      .we_i(chip_we),
      .waddr_i(waddr),
      .wdata_i(wdata),
      .raddr_i(chip_raddr),
      .rdata_o(chip_rdata),
      .served_i(served),
      .lost_i(lost),
      .pin_we_o(pin_we_o),
      .irq_i(irq_i),
      .irq_err_en_i(irq_err_en_i),
      .irq_o(irq_o)
   );

endmodule
