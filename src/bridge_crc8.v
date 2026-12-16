`default_nettype none

// One accepted A-to-B byte per update. MSB first, no reflection or final XOR.
module bridge_crc8 (
    input  wire        clk,
    input  wire        reset,
    input  wire        start,
    input  wire [7:0]  seed,
    input  wire [7:0]  polynomial,
    input  wire        valid,
    input  wire [7:0]  data,
    output reg  [7:0]  crc
);
    reg [7:0] next_crc;
    integer i;
    always @* begin
        next_crc = crc ^ data;
        for (i = 0; i < 8; i = i + 1)
            next_crc = {next_crc[6:0], 1'b0} ^ (next_crc[7] ? polynomial : 8'd0);
    end
    always @(posedge clk) begin
        if (reset) crc <= 0;
        else if (start) crc <= seed;
        else if (valid) crc <= next_crc;
    end
endmodule

`default_nettype wire
