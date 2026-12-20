`default_nettype none

module gpio_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire [7:0] ui_in,
    input wire [7:0] uio_in
);
    wire [7:0] uio_out, uio_oe;
    wire [39:0] routes;
    wire [3:0] out_a, out_b, oe_a, oe_b;
    wire run, spi_guard, fault, commit;
    wire [7:0] cmd, addr;
    wire [15:0] wdata;

    // gpio.sby exposes the control registers and the host and engine buses.
    tt_um_sh4d0w074_wireduet dut (
        .clk(clk), .rst_n(rst_n), .ena(ena),
        .ui_in(ui_in), .uo_out(), .uio_in(uio_in),
        .uio_out(uio_out), .uio_oe(uio_oe),
        .run(run), .routes(routes), .spi_guard(spi_guard), .fault(fault),
        .out_a(out_a), .out_b(out_b), .oe_a(oe_a), .oe_b(oe_b),
        .commit(commit), .cmd(cmd), .addr(addr), .wdata(wdata)
    );

    wire active = rst_n && ena && run && !fault;
    wire deselected = spi_guard && uio_in[0];
    wire control = commit && addr == 0 && wdata == 0;
    wire start = control && cmd == 8'h03;
    wire stop = control && cmd == 8'h04;
    reg past_valid = 0;

    // No initial-state assumption. Check release even before a clock edge.
    always @* begin
        if (!active) released: assert (uio_oe == 0);
        if (deselected) spi_idle: assert (!uio_oe[3] && !uio_out[4]);
    end

    always @(posedge clk) begin
        past_valid <= 1;
        if (past_valid) begin
            if ($past(!rst_n || !ena || stop))
                stopped: assert (!run && uio_oe == 0);
            else
                run_control: assert (run == $past(run || start));
        end
    end

    genvar i;
    generate for (i = 0; i < 8; i = i + 1) begin : pin
        wire [4:0] route = routes[5*i +: 5];
        // Decode the engine and lane separately from the RTL's eight-way mux.
        wire [1:0] lane = route[1:0];
        wire enabled = route[2] ? oe_b[lane] : oe_a[lane];
        wire value = route[2] ? out_b[lane] : out_a[lane];
        // Only the SPI image's dedicated READY route stays enabled through
        // engine A's restart. A high CS suppresses MISO and forces READY low.
        wire keep_ready = i == 4 && spi_guard && route == 5'h11;
        wire mask_miso = i == 3 && deselected;
        wire mask_ready = i == 4 && deselected;

        always @* begin
            if (route[3])
                open_drain_low: assert (!uio_out[i]);

            if (!active || !route[4] || (!enabled && !keep_ready) || mask_miso)
                disabled: assert (!uio_oe[i]);
            else if (route[3])
                open_drain_enable: assert (uio_oe[i] == !value);
            else
                push_pull: assert (uio_oe[i] && uio_out[i] == (value && !mask_ready));
        end

        // A host write updates exactly one route, only while stopped.
        wire write_here = commit && !run && cmd == 8'h01 &&
                          addr == 8'h40 + i && wdata[15:5] == 0;
        always @(posedge clk) begin
            if (past_valid) begin
                if ($past(!rst_n || !ena))
                    cleared: assert (route == 0);
                else if ($past(write_here))
                    programmed: assert (route == $past(wdata[4:0]));
                else
                    unchanged: assert (route == $past(route));
            end
        end
    end endgenerate

    // Require a sampled reset for witnesses only. Show a single source
    // feeding push-pull UIO0 and open-drain UIO1 at both logic levels.
    reg seen_reset = 0;
    always @(posedge clk) begin
        if (!rst_n) seen_reset <= 1;
        if (seen_reset && active) begin
            if (routes[9:0] == {5'h1c, 5'h14} && oe_b[0]) begin
                shared_high: cover (out_b[0] && uio_oe[1:0] == 2'b01 && uio_out[1:0] == 2'b01);
                shared_low: cover (!out_b[0] && uio_oe[1:0] == 2'b11 && uio_out[1:0] == 0);
            end
            both_engines: cover (routes[4:0] == 5'h10 && routes[39:35] == 5'h17 &&
                                 uio_oe[0] && uio_oe[7] && uio_out[0] != uio_out[7]);
            route_off: cover (routes[4:0] == 0 && oe_a[0] && !uio_oe[0]);
            source_off: cover (routes[4:0] == 5'h10 && !oe_a[0] && !uio_oe[0]);
            if (spi_guard && routes[24:15] == {5'h11, 5'h10}) begin
                // CS rises while the engine still requests a high READY
                // and MISO drive. Both pins must already be safe.
                spi_release: cover ($past(active && !uio_in[0] && uio_oe[3] && uio_out[4]) &&
                                    uio_in[0] && oe_a[1:0] == 3 && out_a[1] &&
                                    !uio_oe[3] && uio_oe[4] && !uio_out[4]);
                ready_held: cover ($past(active && !uio_in[0] && oe_a[1] && uio_out[4]) &&
                                   uio_in[0] && !oe_a[1] && uio_oe[4] && !uio_out[4]);
            end
        end

        // Keep a drive request present to isolate each cause of release.
        if (past_valid && $past(seen_reset && uio_oe[0]) &&
            routes[4:0] == 5'h10 && oe_a[0] && uio_oe == 0) begin
            reset_release: cover (!rst_n && ena && run && !fault);
            deselect_release: cover (rst_n && !ena && run && !fault);
            fault_release: cover (rst_n && ena && run && fault);
            stop_release: cover (rst_n && ena && !run && !fault && $past(stop));
        end
    end
endmodule

`default_nettype wire
