`timescale 1ns / 1ps

// A 4-bit counter with synchronous reset
module {{ident}} (
    input  wire       clk,
    input  wire       rst,
    output reg  [3:0] count
);
    always @(posedge clk) begin
        if (rst) count <= 4'd0;
        else     count <= count + 4'd1;
    end
endmodule
