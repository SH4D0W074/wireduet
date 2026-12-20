`default_nettype none

// Parallel configuration port behind the SPI host. Cold reset invalidates
// both program images. Holding run low resets execution but retains the code.
module bridge_pair #(
    parameter [2:0] IDLE_A = 3'b000,
    parameter [2:0] IDLE_B = 3'b010
) (
    input  wire        clk,
    input  wire        reset,
    input  wire        run,
    input  wire [1:0]  slow,     // {B, A}, set for one tick per six clocks
    input  wire        spi_guard, // A is the SPI+READY target, CS_n on pin 0
    input  wire        load_we,
    input  wire [5:0]  load_addr,  // {engine_select, word_address}
    input  wire [15:0] load_word,
    input  wire [7:0]  pins,
    output wire [3:0]  out_a,      // {controls[2:0], data}
    output wire [3:0]  out_b,
    output wire [3:0]  oe_a,
    output wire [3:0]  oe_b,
    output wire [15:0] read_word,  // stopped only, zero for an unwritten word
    output wire [7:0]  synced,
    output wire        byte_valid, // accepted A-to-B transfer
    output wire [7:0]  byte_data,
    output wire [1:0]  tx_drop,    // rejected nonblocking offers, {B, A}
    output reg  [1:0]  timeout,
    output reg         fault
);
    wire [4:0] pc_a, pc_b;
    wire [15:0] instr_a, instr_b;
    wire valid_a, valid_b;
    wire fault_now_a, fault_now_b;
    wire timeout_a, timeout_b;
    wire stop = reset || !run;
    wire clear_exec = stop || fault || fault_now_a || fault_now_b;
    wire write = load_we && !run;

    // One physical clock. Both engines start on the first running edge.
    // Keep synchronizers and both queues live between instruction ticks.
    reg [2:0] phase;
    always @(posedge clk) begin
        if (clear_exec || phase == 3'd5) phase <= 0;
        else phase <= phase + 1'b1;
    end
    wire tick_a = !slow[0] || phase == 0;
    wire tick_b = !slow[1] || phase == 0;

    // Clear both engines on the offending edge. Pins are driven directly by
    // registers, with no combinational fault mux on protocol clock outputs.
    always @(posedge clk) begin
        if (stop) begin
            fault <= 1'b0;
            timeout <= 0;
        end else if (!fault && (fault_now_a || fault_now_b)) begin
            fault <= 1'b1;
            timeout <= {timeout_b, timeout_a};
        end
    end

    (* ASYNC_REG = "TRUE" *) reg [7:0] sync1, sync2;
    assign synced = sync2;
    always @(posedge clk) begin
        if (clear_exec) begin
            sync1 <= 8'hff;
            sync2 <= 8'hff;
        end else begin
            sync1 <= pins;
            sync2 <= sync1;
        end
    end

    // Share each asynchronous fetch port with stopped-state inspection.
    assign read_word = run ? 16'd0 :
                       load_addr[5] ? (valid_b ? instr_b : 16'd0) :
                                      (valid_a ? instr_a : 16'd0);
    bridge_store store_a (
        .clk(clk), .reset(reset), .write(write && !load_addr[5]),
        .address(load_addr[4:0]), .word(load_word), .pc(run ? pc_a : load_addr[4:0]),
        .instr(instr_a), .instr_valid(valid_a)
    );
    bridge_store store_b (
        .clk(clk), .reset(reset), .write(write && load_addr[5]),
        .address(load_addr[4:0]), .word(load_word), .pc(run ? pc_b : load_addr[4:0]),
        .instr(instr_b), .instr_valid(valid_b)
    );

    wire push_ab, ready_ab, pop_ab, valid_ab;
    wire push_ba, ready_ba, pop_ba, valid_ba;
    wire [7:0] tx_a, tx_b, rx_a, rx_b;

    // Only the target restarts on CS rising. Use the synchronized edge
    // even if the engine is paused or SCK stopped. B owns committed work.
    reg prev_cs_n;
    always @(posedge clk) begin
        if (clear_exec) prev_cs_n <= 1;
        else prev_cs_n <= sync2[0];
    end
    wire frame_end = spi_guard && sync2[0] && !prev_cs_n;
    wire reset_a = clear_exec || frame_end;
    wire issue_a = tick_a && !frame_end;

    // The guarded protocol has one reply per accepted request. Flush any
    // queued reply at deselection. If B is still busy, discard its next
    // reply and hold a fresh PUSH until that reply has been consumed.
    reg pending, draining;
    always @(posedge clk) begin
        if (clear_exec || !spi_guard || push_ba) begin
            pending <= 0;
            draining <= 0;
        end else begin
            if (push_ab) pending <= 1;
            if (frame_end && pending) draining <= 1;
        end
    end
    wire discard_reply = frame_end || draining;
    assign byte_valid = push_ab;
    assign byte_data = tx_a;
    bridge_engine #(.IDLE_CONTROLS(IDLE_A)) engine_a (
        .clk(clk), .reset(reset_a), .tick(issue_a), .pins(sync2),
        .instr(instr_a), .instr_valid(valid_a), .pc(pc_a),
        .rx_valid(valid_ba), .rx_data(rx_a), .rx_pop(pop_ba),
        .tx_ready(ready_ab && !pending), .tx_push(push_ab), .tx_drop(tx_drop[0]), .tx_data(tx_a),
        .controls(out_a[3:1]), .data_out(out_a[0]), .drive_oe(oe_a),
        .fault(), .fault_now(fault_now_a), .timeout_now(timeout_a)
    );
    bridge_engine #(.IDLE_CONTROLS(IDLE_B)) engine_b (
        .clk(clk), .reset(clear_exec), .tick(tick_b), .pins(sync2),
        .instr(instr_b), .instr_valid(valid_b), .pc(pc_b),
        .rx_valid(valid_ab), .rx_data(rx_b), .rx_pop(pop_ab),
        .tx_ready(ready_ba), .tx_push(push_ba), .tx_drop(tx_drop[1]), .tx_data(tx_b),
        .controls(out_b[3:1]), .data_out(out_b[0]), .drive_oe(oe_b),
        .fault(), .fault_now(fault_now_b), .timeout_now(timeout_b)
    );
    bridge_fifo a_to_b (
        .clk(clk), .reset(clear_exec), .push(push_ab), .write_data(tx_a),
        .ready(ready_ab), .pop(pop_ab), .read_data(rx_b), .valid(valid_ab)
    );
    bridge_fifo b_to_a (
        .clk(clk), .reset(clear_exec || discard_reply), .push(push_ba), .write_data(tx_b),
        .ready(ready_ba), .pop(pop_ba), .read_data(rx_a), .valid(valid_ba)
    );
endmodule

`default_nettype wire
