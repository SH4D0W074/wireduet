`default_nettype none

// Single-clock loading port and asynchronous instruction fetch. Resetting
// validity instead of the payload keeps program RAM out of the reset tree.
module bridge_store (
    input  wire        clk,
    input  wire        reset,
    input  wire        write,
    input  wire [4:0]  address,
    input  wire [15:0] word,
    input  wire [4:0]  pc,
    output wire [15:0] instr,
    output wire        instr_valid
);
    reg [15:0] words [0:31];
    reg [31:0] loaded;

    always @(posedge clk) begin
        if (reset) begin
            loaded <= 0;
        end else if (write) begin
            words[address] <= word;
            loaded[address] <= 1'b1;
        end
    end

    assign instr = words[pc];
    assign instr_valid = loaded[pc];
endmodule

`default_nettype wire
