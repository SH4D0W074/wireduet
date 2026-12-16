`default_nettype none

// Mode 0, MSB first. Keep each SCK phase, CS setup, hold and idle time
// at least five clk periods. SCK never clocks the internal logic.
module bridge_spi (
    input  wire        clk,
    input  wire        reset,
    input  wire        sck,
    input  wire        cs_n,
    input  wire        mosi,
    output wire        miso,
    output wire [7:0]  cmd,
    output wire [7:0]  addr,
    output reg  [15:0] wdata,
    input  wire [15:0] rdata,
    output wire        commit
);
    (* ASYNC_REG = "TRUE" *) reg [2:0] sync1, sync2;
    wire cs_sync = sync2[2];
    wire clock_in = sync2[1];
    wire data_in = sync2[0];
    reg last_sck, armed;
    reg [5:0] bits;
    reg [15:0] header, reply;

    assign {cmd, addr} = header;
    // Only the final output gate uses raw CS, so deselection silences MISO
    // immediately even when the host aborts during a nonzero reply.
    assign miso = !cs_n && reply[15];
    // The first synchronised high cycle closes the frame. The same edge
    // that consumes the strobe also clears the count.
    assign commit = !reset && cs_sync && bits == 6'd32;

    always @(posedge clk) begin
        if (reset) begin
            // A synthetic high here would accept the tail of an interrupted
            // frame. Require an actual idle sample after reset before arming.
            sync1 <= 0;
            sync2 <= 0;
            last_sck <= 0;
            armed <= 0;
            bits <= 0;
            header <= 0;
            wdata <= 0;
            reply <= 0;
        end else begin
            sync1 <= {cs_n, sck, mosi};
            sync2 <= sync1;
            last_sck <= clock_in;
            if (cs_sync) begin
                armed <= 1;
                bits <= 0;
                reply <= 0;
            end else if (armed) begin
                if (clock_in && !last_sck) begin
                    // Saturate at 33 so even very long frames stay invalid.
                    if (bits <= 32) bits <= bits + 1'b1;
                    if (bits < 16)      header <= {header[14:0], data_in};
                    else if (bits < 32) wdata <= {wdata[14:0], data_in};
                end else if (!clock_in && last_sck) begin
                    if (bits == 16) reply <= rdata;
                    else            reply <= {reply[14:0], 1'b0};
                end
            end
        end
    end
endmodule

`default_nettype wire
