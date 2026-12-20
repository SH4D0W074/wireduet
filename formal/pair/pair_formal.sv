`default_nettype none

// Score each direction from the two engines' accepted transfers. Use
// the actual receiving shift register to check end-to-end byte delivery.
module channel_check (
    input wire       clk, started, flush, blocked,
    input wire       push, pop, drop, ready, valid,
    input wire [7:0] sent, received,
    input wire [1:0] used,
    input wire [7:0] head, tail
);
    reg [1:0] count;
    reg [15:0] history;
    wire [7:0] oldest = count == 2 ? history[15:8] : history[7:0];
    always @(posedge clk) begin
        if (flush) count <= 0;
        else begin
            count <= count + push - pop;
            if (push) history <= {history[7:0], sent};
        end
        if (started) begin
            capacity: assert (used == count && count <= 2);
            credit: assert (ready == (!blocked && count < 2));
            available: assert (valid == (count != 0));
            if (push) accepted: assert (ready && !drop);
            if (drop) rejected: assert (!ready);
            if (pop) readable: assert (valid);
            if (count != 0) first: assert (head == oldest);
            if (count == 2) second: assert (tail == history[7:0]);
            if ($past(started && pop))
                delivered: assert (received == $past(oldest));
        end
    end
endmodule

module pair_formal (
    input wire       clk, reset, run, spi_guard,
    input wire [1:0] slow,
    input wire [7:0] pins
);
    wire [3:0] out_a, out_b, oe_a, oe_b;
    wire [1:0] timeout, tx_drop;
    wire [7:0] synced, byte_data;
    wire fault, byte_valid;
    bridge_pair dut (
        .clk(clk), .reset(reset), .run(run), .spi_guard(spi_guard), .slow(slow),
        .load_we(1'b0), .load_addr(6'd0), .load_word(16'd0), .pins(pins),
        .out_a(out_a), .out_b(out_b), .oe_a(oe_a), .oe_b(oe_b), .read_word(),
        .synced(synced), .byte_valid(byte_valid), .byte_data(byte_data),
        .tx_drop(tx_drop), .timeout(timeout), .fault(fault)
    );

    reg started = 0;
    wire stop = reset || !run;
    wire trap_a = dut.engine_a.fault_now;
    wire trap_b = dut.engine_b.fault_now;
    wire clear = stop || fault || trap_a || trap_b;
    wire push_a = dut.engine_a.tx_push;
    wire push_b = dut.engine_b.tx_push;
    wire pop_a = dut.engine_a.rx_pop;
    wire pop_b = dut.engine_b.rx_pop;

    // Reconstruct the deselect event from the external samples. A global
    // clear primes both synchroniser stages and the edge detector high.
    reg [2:0] cs_history;
    wire deselect = spi_guard && cs_history[2:1] == 2'b01;
    always @(posedge clk) begin
        if (!started) assume (reset);
        started <= 1;
        if (clear) cs_history <= 3'b111;
        else cs_history <= {cs_history[1:0], pins[0]};
    end

    // Guarded images pair each committed A request with one B response.
    // Classify transfers, with no assumption that B ever responds.
    typedef enum logic [1:0] {IDLE, WAITING, CANCELLED} state_t;
    state_t state;
    always @(posedge clk) begin
        if (clear || !spi_guard || push_b) state <= IDLE;
        else if (push_a) state <= WAITING;
        else if (deselect && state == WAITING) state <= CANCELLED;
    end

    channel_check ab (
        .clk(clk), .started(started), .flush(clear), .blocked(state != IDLE),
        .push(push_a), .pop(pop_b), .drop(tx_drop[0]),
        .ready(dut.engine_a.tx_ready), .valid(dut.engine_b.rx_valid),
        .sent(dut.engine_a.shift), .received(dut.engine_b.shift),
        .used(dut.a_to_b.used), .head(dut.a_to_b.head), .tail(dut.a_to_b.tail)
    );
    channel_check ba (
        .clk(clk), .started(started), .flush(clear || deselect || state == CANCELLED),
        .blocked(1'b0), .push(push_b), .pop(pop_a), .drop(tx_drop[1]),
        .ready(dut.engine_b.tx_ready), .valid(dut.engine_a.rx_valid),
        .sent(dut.engine_b.shift), .received(dut.engine_a.shift),
        .used(dut.b_to_a.used), .head(dut.b_to_a.head), .tail(dut.b_to_a.tail)
    );

    wire a_idle = dut.pc_a == 0 && oe_a == 0 && out_a == 0;
    wire b_idle = dut.pc_b == 0 && oe_b == 0 && out_b == 4;
    always @(posedge clk) begin
        if (started) begin
            cs_path: assert ({dut.prev_cs_n, synced[0], dut.sync1[0]} == cs_history);
            edge_detect: assert (dut.frame_end == deselect);
            valid_state: assert (state inside {IDLE, WAITING, CANCELLED});
            outstanding: assert (dut.pending == (state != IDLE));
            draining: assert (dut.draining == (state == CANCELLED));
            if (state == CANCELLED)
                quarantined: assert (!push_a && !pop_a && !dut.engine_a.rx_valid);
            if (deselect)
                cancel_issue: assert (!push_a && !pop_a && !tx_drop[0] && !trap_a);
            if ($past(deselect))
                cancel_effect: assert (a_idle && !dut.engine_a.rx_valid);
            keep_peer: assert (dut.engine_b.reset == clear);
            crc_strobe: assert (byte_valid == push_a);
            if (byte_valid) crc_byte: assert (byte_data == dut.engine_a.shift);
            if (clear)
                cancelled: assert (!(push_a || push_b || pop_a || pop_b || |tx_drop));
            if ($past(clear))
                parked: assert (a_idle && b_idle && !dut.valid_ab && !dut.valid_ba &&
                                dut.phase == 0 && synced == 8'hff && state == IDLE);
            if ($past(stop))
                stopped: assert (!fault && timeout == 0);
            else if ($past(fault))
                retained: assert (fault && $stable(timeout));
            else begin
                propagated: assert (fault == $past(trap_a || trap_b));
                cause: assert (timeout == $past({dut.engine_b.timeout_now,
                                                   dut.engine_a.timeout_now}));
            end
        end
    end

    // Include the resulting state in the trace, even for a one-cycle pulse.
    always @(posedge clk) begin
        if (started && $past(started)) begin
            both_push: cover ($past(push_a && push_b) && dut.valid_ab && dut.valid_ba);
            both_pop: cover ($past(pop_a && pop_b) && !dut.valid_ab && !dut.valid_ba);
            replace_head: cover ($past(push_a && pop_b) && dut.valid_ab);
            first_fault: cover ($past(!stop && !fault && trap_a && !trap_b &&
                                       !dut.tick_b && oe_b != 0) && fault && b_idle);
            second_fault: cover ($past(!stop && !fault && !trap_a && trap_b &&
                                        dut.valid_ab && dut.valid_ba) && fault && a_idle);
            both_timeout: cover (timeout == 3 && fault);
            restart: cover ($past(started && fault && !run) && run && !clear && push_a);
            abort_wait: cover ($past(deselect && !dut.tick_a && dut.valid_ab) &&
                               state == CANCELLED && dut.valid_ab);
            abort_queued: cover ($past(!clear && deselect && dut.valid_ba) && !dut.valid_ba);
            abort_on_reply: cover ($past(deselect && state == WAITING && push_b) &&
                                   state == IDLE && !dut.valid_ba);
            discard_late: cover ($past(state == CANCELLED && push_b && !synced[0]) &&
                                 !dut.valid_ba && push_a && spi_guard);
        end
    end
endmodule

`default_nettype wire
