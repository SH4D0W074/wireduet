`default_nettype none

// The host and protocol interfaces are independent. All state uses clk.
module tt_um_sh4d0w074_wireduet #(
    parameter ENABLE_CRC = 1
) (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
    localparam [7:0] WRITE = 1, READ = 2, START = 3, STOP = 4,
                     STATUS = 5, CLEAR = 6, ERASE = 7;
    wire reset = !rst_n || !ena;
    wire [7:0] cmd, addr;
    wire [15:0] wdata;
    reg  [15:0] rdata;
    wire miso, commit;
    bridge_spi host (
        .clk(clk), .reset(reset), .mosi(ui_in[0]), .sck(ui_in[1]), .cs_n(ui_in[2]),
        .miso(miso), .cmd(cmd), .addr(addr), .wdata(wdata), .rdata(rdata), .commit(commit)
    );

    reg run, command_error;
    reg [39:0] routes;
    reg [4:0] capture_cfg;
    reg [15:0] crc_cfg;
    reg [1:0] slow;
    reg spi_guard;
    wire [15:0] read_word, ticks, stamp;
    wire [7:0] crc, synced, byte_data;
    wire [3:0] out_a, out_b, oe_a, oe_b;
    wire [1:0] timeout, tx_drop;
    reg [1:0] tx_drops;
    wire fault, byte_valid, level, valid, overrun;
    wire running = run && !fault;
    wire is_word = addr < 8'h40;
    wire is_route = addr[7:3] == 5'b01000;
    wire [5:0] route_offset = {1'b0, addr[2:0], 2'b00} + {3'b000, addr[2:0]};
    wire control = commit && addr == 0 && wdata == 0;
    wire start = control && cmd == START && !run;
    wire stop = control && cmd == STOP;
    wire clear = control && cmd == CLEAR;
    wire erase = control && cmd == ERASE && !run;
    wire write = commit && cmd == WRITE && !run;
    wire [15:0] status = {4'd0, tx_drops, run, command_error, (ENABLE_CRC != 0),
                          level, overrun, valid, timeout, fault, running};

    // Preserve evidence across STOP and faults. A new loss wins over CLEAR.
    always @(posedge clk) begin
        if (reset || start) tx_drops <= 0;
        else if (clear) tx_drops <= tx_drop;
        else tx_drops <= tx_drops | tx_drop;
    end

    // Snapshot reads on the falling SPI edge after the address. No program
    // fetch port is shared with the host while either engine is running.
    always @* begin
        rdata = 0;
        if (cmd == STATUS && addr == 0) rdata = status;
        else if (cmd == READ) begin
            if (is_word) rdata = read_word;
            else if (is_route) rdata = {11'd0, routes[route_offset +: 5]};
            else case (addr)
                8'h48: rdata = {11'd0, capture_cfg};
                8'h49: rdata = crc_cfg;
                8'h4a: rdata = {8'd0, crc};
                8'h4b: rdata = stamp;
                8'h4c: rdata = ticks;
                8'h4d: rdata = {14'd0, slow};
                8'h4e: rdata = {15'd0, spi_guard};
                default: rdata = 0;
            endcase
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            run <= 0;
            routes <= 0;
            command_error <= 0;
            capture_cfg <= 0;
            crc_cfg <= 16'h0007;
            slow <= 0;
            spi_guard <= 0;
        end else if (commit) begin
            if (start) run <= 1;
            else if (stop) run <= 0;
            else if (clear) command_error <= 0;
            else if (write) begin
                if (is_route && wdata[15:5] == 0) routes[route_offset +: 5] <= wdata[4:0];
                else if (addr == 8'h48 && wdata[15:5] == 0) capture_cfg <= wdata[4:0];
                else if (addr == 8'h49) crc_cfg <= wdata;
                else if (addr == 8'h4d && wdata[15:2] == 0) slow <= wdata[1:0];
                else if (addr == 8'h4e && wdata[15:1] == 0) spi_guard <= wdata[0];
                else if (!is_word) command_error <= 1;
            end else if (cmd == READ) begin
                if ((is_word && run) || addr > 8'h4e || wdata != 0) command_error <= 1;
            end else if (!erase && !(control && cmd == STATUS)) command_error <= 1;
        end
    end

    bridge_pair pair (
        .clk(clk), .reset(reset || erase), .run(run && !stop), .slow(slow), .spi_guard(spi_guard),
        .load_we(write && is_word), .load_addr(addr[5:0]), .load_word(wdata),
        .pins(uio_in), .out_a(out_a), .out_b(out_b), .fault(fault),
        .oe_a(oe_a), .oe_b(oe_b), .read_word(read_word), .synced(synced),
        .timeout(timeout), .byte_valid(byte_valid), .byte_data(byte_data),
        .tx_drop(tx_drop)
    );
    wire [7:0] pin_out, pin_oe;
    bridge_gpio pins (
        .active(!reset && running), .routes(routes), .values({out_b, out_a}),
        .enables({oe_b, oe_a}), .pin_out(pin_out), .pin_oe(pin_oe)
    );
    // Raw CS only inhibits the pad drivers. The synchronizer in the pair
    // handles all state changes. READY stays driven low while A restarts.
    wire deselected = spi_guard && uio_in[0];
    wire ready_oe = spi_guard && !reset && running && routes[24:20] == 5'h11;
    assign uio_oe = {pin_oe[7:5], pin_oe[4] || ready_oe,
                     pin_oe[3] && !deselected, pin_oe[2:0]};
    assign uio_out = {pin_out[7:5], pin_out[4] && !deselected, pin_out[3:0]};
    bridge_capture capture (
        .clk(clk), .restart(reset || start), .active(running && !stop), .clear(clear),
        .config_bits(capture_cfg), .synced(synced), .ticks(ticks), .stamp(stamp),
        .level(level), .valid(valid), .overrun(overrun)
    );
    generate if (ENABLE_CRC != 0) begin : with_crc
        bridge_crc8 checksum (
            .clk(clk), .reset(reset), .start(start), .seed(crc_cfg[15:8]),
            .polynomial(crc_cfg[7:0]), .valid(byte_valid), .data(byte_data), .crc(crc)
        );
    end else begin : without_crc
        assign crc = 0;
    end endgenerate

    assign uo_out = reset ? 8'd0 :
        {1'b0, command_error, overrun, valid, |timeout, fault, running, miso};
    wire _unused = &{ui_in[7:3], 1'b0};
endmodule

`default_nettype wire
