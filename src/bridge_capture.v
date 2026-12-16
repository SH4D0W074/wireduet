`default_nettype none

// First edge wins. Further matching edges set overrun without tearing a read.
module bridge_capture (
    input  wire        clk,
    input  wire        restart,
    input  wire        active,
    input  wire        clear,
    input  wire [4:0]  config_bits, // falling, rising, pin[2:0]
    input  wire [7:0]  synced,
    output reg  [15:0] ticks,
    output reg  [15:0] stamp,
    output reg         level,
    output reg         valid,
    output reg         overrun
);
    wire sample = synced[config_bits[2:0]];
    reg previous;
    reg [2:0] warm;
    wire selected = sample ? config_bits[3] : config_bits[4];
    always @(posedge clk) begin
        if (restart) begin
            ticks <= 0;
            previous <= 0;
            warm <= 0;
        end else if (active) begin
            ticks <= ticks + 1'b1;
            previous <= sample;
            // Two synchroniser stages and one baseline sample.
            warm <= {warm[1:0], 1'b1};
        end
        if (restart || clear) begin
            stamp <= 0;
            level <= 0;
            valid <= 0;
            overrun <= 0;
        end else if (active && warm[2] && sample != previous && selected) begin
            if (valid) overrun <= 1;
            else begin
                stamp <= ticks;
                level <= sample;
                valid <= 1;
            end
        end
    end
endmodule

`default_nettype wire
