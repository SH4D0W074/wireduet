`timescale 1ns/1ps
`default_nettype none

// Drive and observe only the public ports. The same bench works after synthesis.
module pair_tb;
    reg clk;
    reg [35:0] vector;
    wire [3:0] out_a, out_b;
    wire fault;
    // Named signals for the UART-to-SPI waveform viewer.
    wire uart_rx = vector[0];
    wire cs_n = out_b[2];
    wire sck = out_b[1];
    wire mosi = out_b[0];
    bridge_pair dut (
        .slow(vector[34:33]), .spi_guard(vector[35]),
        .clk(clk), .reset(vector[32]), .run(vector[31]), .load_we(vector[30]),
        .load_addr(vector[29:24]), .load_word(vector[23:8]), .pins(vector[7:0]),
        .out_a(out_a), .out_b(out_b), .fault(fault)
    );

    integer fd, tick;
    initial begin
        clk = 0;
        tick = 0;
        if ($test$plusargs("waves")) begin
            $dumpfile("trace.vcd");
            $dumpvars(0, clk, uart_rx, cs_n, sck, mosi, dut);
        end
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "Cannot open stimulus.txt");
        while (!$feof(fd)) begin
            if ($fscanf(fd, "%h\n", vector) != 1) $fatal(1, "Invalid vector");
            #50 clk = 1;
            #1;
            if (^{fault, out_a, out_b} === 1'bx)
                $fatal(1, "Undefined output at tick %0d", tick);
            $display("%h", {fault, out_a, out_b});
            tick = tick + 1;
            #49 clk = 0;
        end
        $fclose(fd);
    end
endmodule

`default_nettype wire
