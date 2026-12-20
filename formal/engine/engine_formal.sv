`default_nettype none

module engine_formal (
    input wire        clk,
    input wire        reset,
    input wire        tick,
    input wire [15:0] instr,
    input wire        instr_valid,
    input wire [7:0]  pins,
    input wire        rx_valid,
    input wire [7:0]  rx_data,
    input wire        tx_ready
);
    // Decode complete ISA encodings, including reserved bits. Treat the
    // three forms of opcode A as distinct instructions.
    typedef enum logic [4:0] {
        BAD, WAIT_PIN, BR, COUNT, IN_BIT, LOOP, PUSH, PUSHNB, PULL, OUT_BIT,
        SET, JMP, CALL, RET, DRIVE, TIMEOUT, LDI, WAITRX
    } operation_t;
    operation_t op;
    always_comb begin
        casez (instr)
            16'h1???:                 op = WAIT_PIN;
            16'b0010_????_000?_????: op = BR;
            16'h3???:                 op = COUNT;
            16'h4???:                 op = IN_BIT;
            16'b0101_0000_000?_????: op = LOOP;
            16'h60??:                 op = PUSH;
            16'h61??:                 op = PUSHNB;
            16'h70??:                 op = PULL;
            16'h8???:                 op = OUT_BIT;
            16'b1001_0???_????_????: op = SET;
            16'b1010_0000_000?_????: op = JMP;
            16'b1010_0001_000?_????: op = CALL;
            16'ha200:                 op = RET;
            16'hb???:                 op = DRIVE;
            16'hc???:                 op = TIMEOUT;
            16'hd0??:                 op = LDI;
            16'he0??:                 op = WAITRX;
            default:                  op = BAD;
        endcase
    end

    // The reference counts missed samples up from zero. The RTL counts
    // down from the programmed limit. A successful WAIT restores the budget.
    typedef struct packed {
        logic [4:0]  pc, link, iterations;
        logic [7:0]  delay, payload;
        logic [3:0]  values, enables;
        logic [11:0] limit, misses;
        logic        idle, fault;
    } state_t;
    state_t cur, next;
    logic started = 0;

    wire sample_bit = pins[instr[11:9]];
    wire match_pin = sample_bit == instr[8];
    wire invalid = !instr_valid || op == BAD || (op == LOOP && cur.iterations == 0);
    wire decoding = tick && !cur.fault && cur.delay == 0;
    wire miss = decoding && instr_valid && op == WAIT_PIN && !match_pin;
    wire expires = miss && cur.limit != 0 && cur.misses + 12'd1 == cur.limit;
    wire trap = (tick && cur.delay == 0 && invalid) || expires;
    wire blocked = (op == PUSH && !tx_ready) ||
                   ((op == PULL || op == WAITRX) && !rx_valid);
    wire issue = decoding && !reset && !invalid && !miss && !blocked;

    always_comb begin
        next = cur;
        if (reset) begin
            next = '0;
            next.idle = 1;
        end else if (tick && !cur.fault) begin
            if (cur.delay != 0) begin
                next.delay = cur.delay - 1'b1;
            end else if (trap) begin
                next.fault = 1;
                next.idle = 1;
                next.values = 0;
                next.enables = 0;
            end else if (miss && cur.limit != 0) begin
                next.misses = cur.misses + 1'b1;
            end else if (issue) begin
                next.pc = cur.pc + 5'd1;
                case (op)
                    WAIT_PIN, COUNT, IN_BIT, PUSH, PUSHNB, PULL, OUT_BIT, SET, WAITRX:
                        next.delay = instr[7:0];
                    DRIVE: next.delay = {4'd0, instr[3:0]};
                    default: next.delay = 0;
                endcase
                case (op)
                    WAIT_PIN: next.misses = 0;
                    BR: if (match_pin) next.pc = instr[4:0];
                    COUNT: next.iterations = {1'b0, instr[11:8]} + 5'd1;
                    LOOP: begin
                        next.iterations = cur.iterations - 1'b1;
                        if (next.iterations != 0) next.pc = instr[4:0];
                    end
                    JMP: next.pc = instr[4:0];
                    CALL: begin
                        next.link = next.pc;
                        next.pc = instr[4:0];
                    end
                    RET: next.pc = cur.link;
                    IN_BIT: begin
                        if (instr[8]) begin
                            next.payload = cur.payload >> 1;
                            next.payload[7] = sample_bit;
                        end else begin
                            next.payload = cur.payload << 1;
                            next.payload[0] = sample_bit;
                        end
                    end
                    PULL: next.payload = rx_data;
                    OUT_BIT: begin
                        next.idle = 0;
                        next.values[3:1] = instr[10:8];
                        next.values[0] = instr[11] ? cur.payload[0] : cur.payload[7];
                        next.payload = instr[11] ? cur.payload >> 1 : cur.payload << 1;
                    end
                    SET: begin
                        next.idle = 0;
                        next.values[3:1] = instr[10:8];
                    end
                    DRIVE: begin
                        next.idle = 0;
                        next.values = instr[11:8];
                        next.enables = instr[7:4];
                    end
                    TIMEOUT: begin
                        next.limit = instr[11:0];
                        next.misses = 0;
                    end
                    LDI: next.payload = instr[7:0];
                    default: begin end  // PUSH, PUSHNB and WAITRX preserve the payload.
                endcase
            end
        end
    end

    always @(posedge clk) begin
        if (!started) assume (reset);
        started <= 1;
        cur <= next;
    end

    // Both deployed idle settings see the same arbitrary instruction stream.
    for (genvar i = 0; i < 2; i = i + 1) begin : engine
        localparam logic [2:0] IDLE = i == 0 ? 3'b000 : 3'b010;
        bridge_engine #(.IDLE_CONTROLS(IDLE)) dut (
            .clk(clk), .reset(reset), .tick(tick), .instr(instr), .instr_valid(instr_valid),
            .pins(pins), .rx_valid(rx_valid), .rx_data(rx_data), .tx_ready(tx_ready),
            .rx_pop(), .tx_push(), .tx_drop(), .tx_data(), .pc(), .controls(), .data_out(),
            .drive_oe(), .fault(), .fault_now(), .timeout_now()
        );
        // The peer may reset this engine on any system edge, even during
        // a pause. Otherwise no state can change without an engine tick.
        always @(posedge clk) begin
            if (started && $past(!reset && !tick))
                paused_state: assert ($stable({dut.pc, dut.link, dut.count, dut.delay,
                                              dut.shift, dut.controls, dut.data_out,
                                              dut.drive_oe, dut.timeout_limit,
                                              dut.wait_left, dut.fault}));
        end
        always_comb begin
            if (!tick)
                paused_outputs: assert (!(dut.rx_pop || dut.tx_push || dut.tx_drop ||
                                          dut.fault_now || dut.timeout_now));
            push_strobe: assert (dut.tx_push ==
                                 (issue && (op == PUSH || (op == PUSHNB && tx_ready))));
            drop_strobe: assert (dut.tx_drop == (issue && op == PUSHNB && !tx_ready));
            pop_strobe: assert (dut.rx_pop == (issue && op == PULL));
            if (started) begin
                program_counter: assert (dut.pc == cur.pc);
                return_address: assert (dut.link == cur.link);
                loop_count: assert (dut.count == cur.iterations && dut.count <= 16);
                delay_ticks: assert (dut.delay == cur.delay);
                shift_byte: assert (dut.shift == cur.payload && dut.tx_data == cur.payload);
                pin_controls: assert (dut.controls == (cur.idle ? IDLE : cur.values[3:1]));
                pin_data: assert (dut.data_out == cur.values[0]);
                pin_enables: assert (dut.drive_oe == cur.enables);
                wait_limit: assert (dut.timeout_limit == cur.limit);
                wait_budget: assert (dut.wait_left == cur.limit - cur.misses);
                sticky_fault: assert (dut.fault == cur.fault);
                // The pair uses these causes to clear the engine on this edge.
                fault_cause: assert (dut.fault_now == trap);
                timeout_cause: assert (dut.timeout_now == expires);
            end
        end
    end

    always_comb begin
        if (started)
            bounded_misses: assert (cur.limit == 0 ? cur.misses == 0 : cur.misses < cur.limit);
    end

    // Witnesses use the real engine ports. Repeated stalls below keep the
    // instruction fixed, without constraining the instruction bus in prove.
    wire [4:0] pc = engine[0].dut.pc;
    wire [7:0] delay = engine[0].dut.delay;
    wire [11:0] remaining = engine[0].dut.wait_left;
    wire fault = engine[0].dut.fault;
    wire pop = engine[0].dut.rx_pop;
    wire push = engine[0].dut.tx_push;
    wire drop = engine[0].dut.tx_drop;
    wire [3:0] oe = engine[0].dut.drive_oe;
    wire retry_fifo = decoding && !reset && !invalid && blocked;
    wire first_miss = miss && !reset && cur.limit == 2 && remaining == 2;
    wire bad_fetch = decoding && !reset && invalid;

    always @(posedge clk) begin
        if (started && $past(started)) begin
            jump: cover ($past(issue && op == JMP) && pc == 31);
            pc_wrap: cover ($past(issue && op == LDI && pc == 31) && pc == 0);
            if ($past(issue && op == BR && instr[4:0] != pc + 5'd1)) begin
                branch_taken: cover ($past(match_pin) && pc == $past(instr[4:0]));
                branch_skipped: cover (!$past(match_pin) && pc == $past(pc) + 5'd1);
            end
            wrapped_call: cover ($past(issue && op == CALL && pc == 31 && cur.link != 0, 2) &&
                                 $past(issue && op == RET && pc == 7 && cur.link == 0) && pc == 0);
            count_max: cover ($past(issue && op == COUNT) && engine[0].dut.count == 16);
            loop_taken: cover ($past(issue && op == LOOP && cur.iterations > 1) &&
                               pc == $past(instr[4:0]) && pc != $past(pc) + 5'd1);
            loop_exit: cover ($past(issue && op == LOOP) && engine[0].dut.count == 0);

            // Emit the just-sampled one from each end of the shift register.
            if ($past(issue && op == IN_BIT && sample_bit, 2) &&
                $past(issue && op == OUT_BIT) && engine[0].dut.data_out) begin
                in_lsb_out_msb: cover ($past(instr[8], 2) && !$past(instr[11]));
                in_msb_out_lsb: cover (!$past(instr[8], 2) && $past(instr[11]));
            end
            drive_max_delay: cover ($past(issue && op == DRIVE) && oe == 15 && delay == 15);
            delay_ignores_fetch: cover ($past(issue && op == SET) && delay == 255 &&
                                        tick && !instr_valid && !reset && !engine[0].dut.fault_now);
            delay_ends: cover ($past(tick && !reset && delay == 1 && instr_valid) &&
                               instr == $past(instr) && push);

            if ($past(issue && op == PUSHNB) && pc == $past(pc) + 5'd1) begin
                pushnb_accept: cover ($past(push && !drop && tx_ready));
                pushnb_reject: cover ($past(drop && !push && !tx_ready) && delay == 0);
                pushnb_delayed_reject: cover ($past(drop && instr[7:0] == 255) &&
                                              delay == 255 && tick && !reset && !push && !drop);
            end

            // Hold the same operation across a skipped edge and show it
            // can transfer or fault as soon as the engine ticks again.
            if ($past(!tick && !reset && instr_valid && delay == 0) &&
                instr == $past(instr) && !reset) begin
                paused_offer: cover (op == PUSHNB && $past(!tx_ready) && push);
                paused_pull: cover ($past(rx_valid) && pop);
                paused_expiry: cover ($past(!match_pin && remaining == 1) &&
                                      engine[0].dut.timeout_now);
            end
            paused_clear: cover ($past(!tick && reset && oe != 0) && oe == 0 && pc == 0);

            if ($past(retry_fifo) && instr == $past(instr) && issue) begin
                push_retry: cover (push && engine[0].dut.tx_data != 0);
                pull_retry: cover (pop && rx_data != cur.payload);
                waitrx_retry: cover (op == WAITRX && cur.limit != 0 && !pop);
            end
            if (!reset && $past(first_miss, 2) && $past(instr, 2) == $past(instr)) begin
                final_match: cover ($past(issue && match_pin) && remaining == 2 &&
                                    !fault && pc == $past(pc) + 5'd1);
                final_miss: cover ($past(!reset && engine[0].dut.timeout_now) && fault);
            end
            disabled_timeout: cover ($past(miss && !reset && cur.limit == 0) && miss &&
                                     !reset && instr == $past(instr) && remaining == 0);
            maximum_timeout: cover ($past(miss && !reset && remaining == 4095) &&
                                    instr == $past(instr) && miss && !reset && remaining == 4094);
            expiry_on_clear: cover ($past(expires && reset && engine[0].dut.fault_now) &&
                                    !fault && pc == 0 && remaining == 0);

            if ($past(bad_fetch) && fault) begin
                unloaded: cover (!$past(instr_valid));
                unsupported: cover ($past(instr_valid && instr[15:12] == 4'hf));
                reserved: cover ($past(instr_valid && instr == 16'ha201));
                inactive_loop: cover ($past(instr_valid && op == LOOP));
            end
            fault_release: cover ($past(!reset && trap && oe != 0) && fault && oe == 0);
            fault_holds: cover ($past(fault && tick && !reset && instr == 16'h6000 &&
                                      instr_valid && tx_ready && !push) && fault);
            fault_recovery: cover ($past(fault && reset) && issue && pc == 0);
        end
    end
endmodule

`default_nettype wire
