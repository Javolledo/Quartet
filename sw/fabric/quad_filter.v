// Quadrature decoder with a filter of three equal samples on both inputs. The receive timer gives the samples.
// Pins 0 and 1 are A and B. DIV sets the sample interval. Enable FABEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_end,
   output reg rx_bit, rx_valid, output reg [0:0] ev);
   reg [1:0] a, b, fa, fb;                      // two old samples, and the filtered level with its previous value
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin a <= 0; b <= 0; fa <= 0; fb <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         if (rx_end) begin
            a <= {a[0], pin[0]};  fa[0] <= (&{a, pin[0]}) | (fa[0] & (|{a, pin[0]}));
            b <= {b[0], pin[1]};  fb[0] <= (&{b, pin[1]}) | (fb[0] & (|{b, pin[1]}));
         end
         fa[1] <= fa[0];  fb[1] <= fb[0];
         rx_valid <= (^fa) ^ (^fb);
         rx_bit <= fa[0] ^ fb[1];
         ev[0] <= (^fa) & (^fb);
      end
endmodule
