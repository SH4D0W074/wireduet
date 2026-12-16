`default_nettype none

module store_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       ena,
    input wire [7:0] ui_in,
    input wire [7:0] uio_in,
    input wire [4:0] watch
);
    tt_um_sh4d0w074_wireduet dut (
        .clk(clk), .rst_n(rst_n), .ena(ena),
        .ui_in(ui_in), .uo_out(), .uio_in(uio_in), .uio_out(), .uio_oe()
    );

    // Track the same arbitrary offset in both independent 32-word stores.
    reg started = 0;
    reg [4:0] slot;
    always @(posedge clk) begin
        if (!started) begin
            assume (!rst_n);
            slot <= watch;
        end
        started <= 1;
    end

    wire reset = !rst_n || !ena;
    wire [7:0] addr = dut.addr;
    wire [15:0] data = dut.wdata;
    reg run;
    wire control = dut.commit && addr == 0 && data == 0;
    wire erase = control && dut.cmd == 8'h07 && !run;
    wire stop = control && dut.cmd == 8'h04;
    wire write = dut.commit && dut.cmd == 8'h01 && !run;
    wire read = dut.cmd == 8'h02;
    wire [7:0] addr_a = {3'b000, slot};
    wire [7:0] addr_b = {3'b001, slot};

    // Bypass the host's write filter in a second instance. The parallel
    // port must independently block both write strobes while running.
    bridge_pair live (
        .clk(clk), .reset(1'b0), .run(1'b1),
        .load_we(dut.commit), .load_addr(addr[5:0]), .load_word(data),
        .pins(uio_in), .out_a(), .out_b(), .oe_a(), .oe_b(), .read_word(),
        .synced(), .byte_valid(), .byte_data(), .timeout(), .fault()
    );
    always @* begin
        parallel_lock: assert (!live.store_a.write && !live.store_b.write);
    end

    // Model the run request independently. A fault does not permit loading.
    always @(posedge clk) begin
        if (reset || stop) run <= 0;
        else if (control && dut.cmd == 8'h03) run <= 1;
    end

    // The reference uses host commands, never the RAM's write enables.
    reg loaded_a, loaded_b;
    reg [15:0] word_a, word_b;
    always @(posedge clk) begin
        if (reset || erase) begin
            loaded_a <= 0;
            loaded_b <= 0;
        end else if (write) begin
            if (addr == addr_a) begin
                loaded_a <= 1;
                word_a <= data;
            end
            if (addr == addr_b) begin
                loaded_b <= 1;
                word_b <= data;
            end
        end
    end

    // Even when neither PC selects this slot, its contents must be retained.
    // Invalid RAM data is unspecified. Only host readback must return zero.
    always @* begin
        if (started) begin
            run_request: assert (dut.run == run);
            host_lock: assert (dut.pair.load_we == (write && addr < 8'h40));
            marks_a: assert (dut.pair.store_a.loaded[slot] == loaded_a);
            marks_b: assert (dut.pair.store_b.loaded[slot] == loaded_b);
            if (loaded_a)
                retained_a: assert (dut.pair.store_a.words[slot] == word_a);
            if (loaded_b)
                retained_b: assert (dut.pair.store_b.words[slot] == word_b);

            // STOP switches the pair to the inspection port on the commit edge.
            if (run && !stop) begin
                if (dut.pair.pc_a == slot) begin
                    valid_a: assert (dut.pair.valid_a == loaded_a);
                    if (loaded_a) fetch_a: assert (dut.pair.instr_a == word_a);
                end
                if (dut.pair.pc_b == slot) begin
                    valid_b: assert (dut.pair.valid_b == loaded_b);
                    if (loaded_b) fetch_b: assert (dut.pair.instr_b == word_b);
                end
            end

            // The SPI host samples a READ reply before committing the frame.
            if (read && addr == addr_a)
                read_a: assert (dut.rdata == (!run && loaded_a ? word_a : 16'd0));
            if (read && addr == addr_b)
                read_b: assert (dut.rdata == (!run && loaded_b ? word_b : 16'd0));
        end
    end

    // Include the result of each control operation in its witness.
    wire fetching = run && !stop && !reset;
    wire both = loaded_a && loaded_b;
    wire readback_a = read && !run && addr == addr_a && !dut.commit;
    wire readback_b = read && !run && addr == addr_b && !dut.commit;
    wire rejected = fetching && dut.commit && dut.cmd == 8'h01 &&
                    addr == addr_b && loaded_b && data != word_b;
    reg attempted = 0;
    always @(posedge clk) begin
        attempted <= started && rejected;
        if (started && !reset && $past(started)) begin
            if (fetching && dut.pair.pc_a == slot && dut.pair.pc_b == slot) begin
                separate_banks: cover (both && dut.pair.instr_a != dut.pair.instr_b);
                valid_zero: cover (slot == 31 && dut.pair.valid_a &&
                                   dut.pair.instr_a == 0 && !dut.pair.valid_b);
            end
            independent_pcs: cover (fetching && dut.pair.pc_a != dut.pair.pc_b &&
                                    dut.pair.valid_a && dut.pair.valid_b);
            private_fetch: cover (fetching && dut.pair.pc_a == slot && loaded_a &&
                                  word_a != 0 && read && addr == addr_a && dut.rdata == 0);
            overwrite: cover ($past(!reset && write && addr == addr_a && loaded_a &&
                                     data != word_a) && readback_a && dut.rdata == word_a);
            blocked_write: cover ($past(attempted && stop && !reset) &&
                                  readback_b && word_b != 0 && dut.rdata == word_b);
            fault_locked: cover ($past(rejected && dut.fault) && fetching &&
                                 dut.pair.pc_b == slot && dut.pair.instr_b == word_b);
            blocked_erase: cover ($past(fetching && control && dut.cmd == 8'h07 && both) &&
                                  fetching && both);
            if ($past(both && word_a != 0 && word_b != 0) && !loaded_a && !loaded_b &&
                readback_a && dut.rdata == 0) begin
                erased: cover ($past(!reset && erase));
                cold_reset: cover ($past(!rst_n && ena));
                deselected: cover ($past(rst_n && !ena));
            end
        end
    end
endmodule

`default_nettype wire
