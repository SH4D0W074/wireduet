`timescale 1ns/1ps
`default_nettype none

module engine_tb;
    reg clk, reset, instr_valid, rx_valid, tx_ready;
    reg [15:0] instr;
    reg [7:0] pins, rx_data;
    wire [4:0] pc;
    wire [2:0] controls;
    wire data_out, fault, rx_pop, tx_push, tx_drop, timeout_now, fault_now;
    wire [3:0] drive_oe;
    wire [7:0] tx_data;

    bridge_engine #(.IDLE_CONTROLS(3'b101)) dut (
        .clk(clk), .reset(reset), .tick(1'b1), .instr(instr), .instr_valid(instr_valid),
        .pins(pins), .rx_valid(rx_valid), .rx_data(rx_data), .tx_ready(tx_ready),
        .pc(pc), .controls(controls), .data_out(data_out), .fault(fault),
        .drive_oe(drive_oe), .fault_now(fault_now), .timeout_now(timeout_now),
        .rx_pop(rx_pop), .tx_push(tx_push), .tx_drop(tx_drop), .tx_data(tx_data)
    );

    integer fd, fields;
    reg pop, push, drop, timed_out, faulting;
    reg [7:0] pushed;
    initial begin
        clk = 0;
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "Cannot open stimulus.txt");
        while (!$feof(fd)) begin
            fields = $fscanf(fd, "%h %h %h %h %h %h %h\n",
                             instr, pins, rx_valid, rx_data, tx_ready, instr_valid, reset);
            if (fields != 7) $fatal(1, "Invalid stimulus");
            // FIFO transfers use pre-edge signals. Registers are inspected after NBA.
            #4;
            pop = rx_pop;
            push = tx_push;
            drop = tx_drop;
            pushed = tx_push ? tx_data : 0;
            timed_out = timeout_now;
            faulting = fault_now;
            #1 clk = 1;
            #1;
            $display("%0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                     pop, push, pushed, fault, controls, data_out,
                     pc, dut.delay, dut.count, dut.shift, drive_oe,
                     dut.timeout_limit, dut.wait_left, timed_out, faulting, dut.link, drop);
            #4 clk = 0;
        end
        $fclose(fd);
    end
endmodule

`default_nettype wire
