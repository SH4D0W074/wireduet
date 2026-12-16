`default_nettype none

module fifo_formal (
    input wire       clk,
    input wire       reset,
    input wire       push,
    input wire [7:0] write_data,
    input wire       pop
);
    wire ready, valid;
    wire [7:0] read_data;
    // fifo.sby exposes these registers only in the proof.
    wire [1:0] used;
    wire [7:0] tail;

    bridge_fifo dut (
        .clk(clk), .reset(reset),
        .push(push), .write_data(write_data), .ready(ready),
        .pop(pop), .read_data(read_data), .valid(valid),
        .used(used), .tail(tail)
    );

    // The first clock clears the FIFO. All later inputs are unrestricted.
    reg started = 0;
    always @(posedge clk) begin
        if (!started) assume(reset);
        started <= 1;
    end

    // The pending bytes are the last 'count' accepted writes. Pops change
    // only the count. Neither acceptance decision uses a DUT output.
    reg [1:0] count;
    reg [15:0] history;
    wire put = push && count < 2;
    wire take = pop && count != 0;
    always @(posedge clk) begin
        if (reset) begin
            count <= 0;
        end else begin
            count <= count + put - take;
            if (put) history <= {history[7:0], write_data};
        end
    end

    always @(posedge clk) begin
        if (started) begin
            capacity: assert (used <= 2);
            occupancy: assert (used == count);
            can_write: assert (ready == (count < 2));
            can_read: assert (valid == (count != 0));

            // Data is unspecified while empty. With two bytes pending,
            // the second byte must also survive an arbitrarily long stall.
            if (count != 0)
                oldest: assert (read_data == (count == 2 ? history[15:8] : history[7:0]));
            if (count == 2)
                newest: assert (tail == history[7:0]);
        end
    end

    // Include the state after each request in the witness trace.
    always @(posedge clk) begin
        if (started && $past(started)) begin
            if ($past(!reset && push && pop)) begin
                empty_push_pop: cover ($past(used == 0) && used == 1);
                replace_head: cover ($past(used == 1) && used == 1 &&
                                     read_data != $past(read_data));
                full_push_pop: cover ($past(used == 2) && used == 1);
            end
            blocked_push: cover ($past(!reset && used == 2 && push && !pop) && used == 2);
            blocked_pop: cover ($past(!reset && used == 0 && !push && pop) && used == 0);
            drain_two: cover ($past(!reset && used == 2 && pop && !push, 2) &&
                              $past(!reset && pop && !push) && used == 0 &&
                              $past(read_data, 2) != $past(read_data));
            reset_full: cover ($past(reset && used == 2) && used == 0);
        end
    end
endmodule

`default_nettype wire
