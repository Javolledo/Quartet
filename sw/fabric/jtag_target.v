// JTAG target. pin 0 = TCK, 1 = TDI, 2 = TMS. line 0 = TDO, 1 = drive TDO, 2 = instruction side (also reset and idle).
// The 16 states of IEEE 1149.1 with the codes of its example, inverted so that zero is Test-Logic-Reset.
// ev[0]: update. ev[1]: capture. The thread loads and reads the registers through the shifter.
// Use DIV 1 and shift LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input [1:0] pin_q,
   output reg [2:0] line, output rx_bit, output reg rx_valid, output tx_stall, output reg [1:0] ev, output rx_cut);
   localparam [3:0] EX2D = 0, EX1D = 1, SHD = 2, PAD = 3, SELI = 4, UPD = 5, CAD = 6, SELD = 7,
                    EX2I = 8, EX1I = 9, SHI = 10, PAI = 11, RTI = 12, UPI = 13, CAI = 14, TLR = 15;
   reg rise;  reg [3:0] nst, next;           // rise: one clock after the edge, when TMS and TDI are still valid
   wire [3:0] st = ~nst;  wire m = pin[2], fall = ~pin[0] & pin_q[0], shift = (st[2:0] == 3'd2);
   always @* case (st)
      TLR:  next = m ? TLR  : RTI;   RTI:  next = m ? SELD : RTI;
      SELD: next = m ? SELI : CAD;   SELI: next = m ? TLR  : CAI;
      CAD:  next = m ? EX1D : SHD;   CAI:  next = m ? EX1I : SHI;
      SHD:  next = m ? EX1D : SHD;   SHI:  next = m ? EX1I : SHI;
      EX1D: next = m ? UPD  : PAD;   EX1I: next = m ? UPI  : PAI;
      PAD:  next = m ? EX2D : PAD;   PAI:  next = m ? EX2I : PAI;
      EX2D: next = m ? UPD  : SHD;   EX2I: next = m ? UPI  : SHI;
      UPD:  next = m ? SELD : RTI;   default: next = m ? SELD : RTI;
   endcase
   assign tx_stall = ~(rise & shift);
   assign rx_cut = ev[1], rx_bit = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin rise <= 0; nst <= 0; line <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         rise <= pin[0] & ~pin_q[0];
         if (rise) nst <= ~next;
         rx_valid <= rise & shift;
         if (fall) line[1:0] <= {shift, tx_bit};
         line[2] <= st[3];
         ev <= {st[2:0] == 3'd6, st[2:0] == 3'd5};
      end
endmodule
