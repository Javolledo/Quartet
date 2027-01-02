// CAN 2.0 bit layer: bit timing with resynchronisation, stuffing in both directions, arbitration, and the first bit of an error flag,
// which has to follow the error so closely that no program can do it.
// Pin 0 = bus. Line 0 = bus, 1 recessive. Line 3 = five equal bits, so a stuff bit comes next, or after a flag the last bit: see `show`.
//
// A bit is one whole period of the receive timer, which ends in the sample point, and then MID + 1 clocks more.
// So the shifter and the CRC move on in the sample point, and the next bit is ready if an early edge starts it.
module fabric (
   input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_half, input tx_act,
   input rx_mid, input rx_end, input rx_hunt, input [3:0] tag,
   output [3:0] line, output rx_bit, output rx_valid, output tx_stall, output restart, output [1:0] ev,
   output crc_bit, output crc_valid);

   wire tag_dominant  = tag[0];   // a dominant level while we send a recessive one is an error
   wire tag_recessive = tag[2];   // two recessive levels are an error: the acknowledge slot of the sender
   wire tag_passive   = tag[3];   // tail an error send a recessive bit, not a dominant one

   reg tail, last, lost, error, bus;
   wire five;
   wire now = pin_q[0];

   // Only an edge to dominant after a recessive sample counts, and not our own. Far from the expected place it is ignored, except
   // while the bus is idle. An edge in the clock of the sample counts for the next bit.
   wire fall  = pin_q[0] & ~pin[0] & last & bus;
   wire near  = tx_half | rx_hunt | rx_end;
   assign restart = (tail & rx_mid) | (fall & (tail | near));

   wire other = (now != last) | rx_hunt;            // outside of a frame nothing is stuffed
   fabric_counter #(.LIMIT(4), .CLR_EN(1)) u_run (.clk(clk), .rst_n(rst_n), .en(rx_end), .clr(other), .q(), .tc(five));

   wire wrong = bus ? (now ? tag_recessive : tag_dominant) : now;
   wire next  = five ? ~last : (tx_bit | ~tx_act);
   // What the bus takes: 0 stays, 1 dominant, 2 recessive, 3 next. All of it changes only in the sample point, so it can be
   // taken in every clock from the start of the bit.
   wire [1:0] take = tail ? 2'd0 : error ? (tag_passive ? 2'd2 : 2'd1) : lost ? 2'd2 : 2'd3;

   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         tail <= 0; last <= 1; lost <= 0; error <= 0; bus <= 1;
      end else begin
         tail <= ~fall & (rx_end | (tail & ~rx_mid));
         if (rx_end) begin
            last  <= now;
            lost  <= (bus & ~now) | (lost & ~rx_hunt);
            error <= (five & ~other) | wrong;
         end
         bus <= take == 0 ? bus : take == 1 ? 1'b0 : take == 2 ? 1'b1 : next;
      end

   // One LUT for two things that are never needed together: the next bit is a stuff bit, and, while nothing is sent and the unit searches for a
   // start bit, the last bit was recessive. The program waits for that one after a flag.
   wire show = five | (last & rx_hunt & ~tx_act);
   assign line = {show, 2'b00, bus};
   // In the search for a start bit nothing is stuffed. The search begins within a bit, and `five` can still be there in its sample point.
   assign rx_bit = now, rx_valid = rx_end & (~five | rx_hunt), tx_stall = show;
   assign crc_bit = now, crc_valid = rx_valid;
   assign ev = {error, lost};
endmodule
