`timescale 1ns/1fs
`default_nettype none

// An independent 115200 baud 8N1 peer. No access to SPI, expected data or clk.
module exchange_peer (
    input wire tx,
    input wire signed [31:0] extra_ticks,
    output reg rx
);
    localparam realtime BIT_NS = 1.0e9 / 115200.0;
    reg [7:0] previous, request, reply;
    integer i;
    initial begin
        rx = 1;
        previous = 8'ha5;
        forever begin : receive_frame
            @(negedge tx);
            #(BIT_NS / 2);
            if (tx === 1) disable receive_frame;  // Ignore a short pulse on release
            for (i = 0; i < 8; i = i + 1) begin
                #(BIT_NS);
                request[i] = tx;
            end
            #(BIT_NS);
            if (tx !== 1) $fatal(1, "Invalid UART stop bit");
            reply = previous;
            previous = request;
            // 14.5 us after the stop centre. A negative delay drops the reply.
            if (extra_ticks >= 0) begin
                #(14500 + extra_ticks * 100);
                rx = 0;
                for (i = 0; i < 8; i = i + 1) begin
                    #(BIT_NS);
                    rx = reply[i];
                end
                #(BIT_NS);
                rx = 1;
                #(BIT_NS);
            end
        end
    end
endmodule

module peripheral_tb;
    reg clk;
    realtime half_period;
    reg [12:0] v;
    integer fd, tick, extra_ticks;
    wire [7:0] uo, data, oe, pads;
    wire rx;
    // Pull up the unconnected TX when B is the local register.
    wire [7:0] external_pins = {v[7], rx, 1'b1, v[4:0]};
    assign pads = (data & oe) | (external_pins & ~oe);

    // Named package signals keep the two waveform captures easy to align.
    wire host_cs_n = v[10];
    wire cs_n = pads[0], sck = pads[1], mosi = pads[2], miso = pads[3];
    wire miso_oe = oe[3], ready = pads[4], uart_tx = pads[5];

    tt_um_sh4d0w074_wireduet dut (
        .clk(clk), .rst_n(v[12]), .ena(v[11]),
        .ui_in({5'd0, v[10:8]}), .uo_out(uo),
        .uio_in(pads), .uio_out(data), .uio_oe(oe)
    );
    exchange_peer peer (.tx(uart_tx), .rx(rx), .extra_ticks(extra_ticks));

    initial begin
        half_period = $test$plusargs("clock60") ? (500.0 / 60.0) : 50.0;
        clk = 0;
        tick = 0;
        if ($test$plusargs("waves")) begin
            $dumpfile("trace.vcd");
            $dumpvars(1, peripheral_tb);
        end
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "Cannot open stimulus.txt");
        if ($fscanf(fd, "%d\n", extra_ticks) != 1) $fatal(1, "Missing peer delay");
        while (!$feof(fd)) begin
            if ($fscanf(fd, "%h\n", v) != 1) $fatal(1, "Invalid vector");
            // Probe after the controller changes CS but before the next
            // active system edge. This checks combinational release in
            // zero-delay simulation, not physical pad propagation time.
            #1;
            if (cs_n && uo[1] && (miso_oe !== 1'b0 || ready !== 1'b0))
                $fatal(1, "Deselected peripheral still driving at %0d", tick);
            #(half_period - 1.0) clk = 1;
            #1;
            if (^{oe,data,uo,pads} === 1'bx) $fatal(1, "Unknown pins at %0d", tick);
            $display("%h", {oe,data,uo,pads});
            tick = tick + 1;
            #(half_period - 1.0) clk = 0;
        end
        $fclose(fd);
        $finish(0);
    end
endmodule

`default_nettype wire
