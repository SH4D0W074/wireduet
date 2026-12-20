`timescale 1ns/1fs
`default_nettype none

// Package pins only. A released wire sees the external level (normally high).
module chip_tb;
    reg clk;
    reg [29:0] v;
    realtime half_period;
    wire [7:0] uo, data, oe;
    wire target = v[13];
    reg ack;
    integer stretch;
    wire [7:0] pads = ((data & oe) | (v[7:0] & ~oe)) &
                      ~{5'd0, stretch != 0, ack, 1'b0};
    wire sda = pads[1];
    wire scl = pads[2];
    wire cs_n = v[10], sck = v[9], mosi = v[8], miso = uo[0];
    wire uart_rx = pads[0];

    tt_um_sh4d0w074_wireduet dut (
        .clk(clk), .rst_n(v[12]), .ena(v[11]),
        .ui_in({5'd0, cs_n, sck, mosi}), .uo_out(uo),
        .uio_in(pads), .uio_out(data), .uio_oe(oe)
    );

    integer fd, tick, edges;
    reg prev_sda, prev_scl;
    initial begin
        half_period = $test$plusargs("clock60") ? (500.0 / 60.0) : 50.0;
        clk = 0;
        tick = 0;
        ack = 0;
        stretch = 0;
        prev_scl = 1;
        prev_sda = 1;
        edges = 0;
        if ($test$plusargs("waves")) begin
            $dumpfile("trace.vcd");
            $dumpvars(1, chip_tb);
        end
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "Cannot open stimulus.txt");
        while (!$feof(fd)) begin
            if ($fscanf(fd, "%h\n", v) != 1) $fatal(1, "Invalid vector");
            #(half_period) clk = 1;
            #1;
            if (^{oe,data,uo,pads} === 1'bx) $fatal(1, "Unknown pins at %0d", tick);
            $display("%h", {oe,data,uo,pads});
            if (target && |(data & oe & 8'h06))
                $fatal(1, "Drove high on an open-drain bus at %0d", tick);
            // The target changes SDA only with SCL low, and can hold SCL low.
            if (!target) begin
                ack <= 0;
                stretch <= 0;
                edges <= 0;
            end else begin
                if (stretch > 0) stretch <= stretch - 1;
                if (prev_sda && !sda && scl) edges <= 0;
                if (!prev_scl && scl) edges <= edges + 1;
                if (prev_scl && !scl) begin
                    ack <= (edges == 8 && !v[14]) || (edges == 17 && !v[15]);
                    // Count low ticks after the first address-bit falling edge.
                    if (edges == 0) stretch <= v[29:16];
                end
            end
            prev_scl <= scl;
            prev_sda <= sda;
            tick = tick + 1;
            #(half_period - 1.0) clk = 0;
        end
        $fclose(fd);
    end
endmodule

`default_nettype wire
