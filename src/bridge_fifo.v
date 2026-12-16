`default_nettype none

// Two-byte FIFO. No bypass on empty and no look-ahead credit on full.
module bridge_fifo (
    input  wire       clk,
    input  wire       reset,
    input  wire       push,
    input  wire [7:0] write_data,
    output wire       ready,
    input  wire       pop,
    output wire [7:0] read_data,
    output wire       valid
);
    reg [1:0] used;
    reg [7:0] head, tail;

    assign ready = used < 2;
    assign valid = used != 0;
    assign read_data = head;

    always @(posedge clk) begin
        if (reset) begin
            used <= 0;
        end else begin
            case ({push && ready, pop && valid})
                2'b10: begin
                    if (valid) tail <= write_data;
                    else       head <= write_data;
                    used <= used + 1'b1;
                end
                2'b01: begin
                    head <= tail;
                    used <= used - 1'b1;
                end
                // Only possible with one byte present. Reader sees the old head.
                2'b11: head <= write_data;
                default: begin end
            endcase
        end
    end
endmodule

`default_nettype wire
