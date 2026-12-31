// ----------------------------------------------------------------------------
// Module    : host
// Purpose   : host port: SPI target that turns each word into one access to a cluster or to the registers of the chip
//             (spec, sections 7 and 12).
// Interface : req_o stays the same until gnt_i, or until a new command cancels it. Address and data of a request, and of a write
//             to the pin matrix, keep their value in the two clocks after they are served. The answer of a read comes one clock
//             after gnt_i.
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

   // TODO: not written yet. The outputs are idle.
   assign miso_o     = 1'b0;
   assign irq_o      = 1'b0;
   assign req_o      = '0;
   assign req_sel_o  = '0;
   assign pin_we_o   = 1'b0;
   assign pin_addr_o = '0;
   assign pin_data_o = '0;

endmodule
