`timescale 1ns/1ps
module fight;
 wires #(.WIRES(1),.DEVICES(2)) w();
 initial begin
 #1 w.pin[0].dev[0].en=1; w.pin[0].dev[1].en=1; w.pin[0].dev[1].out=0;
 #1 $display("opposing drivers: %b",w.pin[0].w); $finish;
 end
endmodule
