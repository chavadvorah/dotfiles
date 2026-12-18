`timescale 1ns / 1ps

// Self-checking testbench: $fatal on a wrong value, so `make test` fails
module tb_{{ident}};
    reg clk = 0;
    reg rst = 1;
    wire [3:0] count;

    {{ident}} dut (.clk(clk), .rst(rst), .count(count));

    always #5 clk = ~clk;

    initial begin
        $dumpfile("build/tb_{{ident}}.vcd");
        $dumpvars(0, tb_{{ident}});
    end

    initial begin
        @(posedge clk) #1 rst = 0;      // one cycle in reset
        repeat (3) @(posedge clk);
        #1;
        if (count !== 4'd3) $fatal(1, "count = %0d after 3 cycles, expected 3", count);
        $display("all tests passed");
        $finish;
    end
endmodule
