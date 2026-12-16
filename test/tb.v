`default_nettype none
`timescale 1ns / 1ps

module tb;
    reg clk, ena, rst_n;
    reg [7:0] ui_in, uio_in;
    wire [7:0] uo_out, uio_out, uio_oe;

    tt_um_sh4d0w074_wireduet user_project (
        .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in),
        .uio_out(uio_out), .uio_oe(uio_oe),
        .ena(ena), .clk(clk), .rst_n(rst_n)
    );

    initial begin
        $dumpfile("tb.fst");
        // Keep the same pin trace size with either RTL or a gate-level netlist.
        $dumpvars(1, tb);
    end
endmodule

`default_nettype wire
