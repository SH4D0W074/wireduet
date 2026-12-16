`timescale 1ns/1ps
`default_nettype none

module spi_tb;
    reg clk;
    reg [19:0] vector;
    wire [7:0] cmd, addr;
    wire [15:0] wdata;
    wire miso, commit;
    // A changing read port exercises both address decoding and snapshot timing.
    wire [15:0] rdata = {cmd, addr} ^ vector[15:0];
    bridge_spi dut (
        .clk(clk), .reset(vector[19]), .cs_n(vector[18]),
        .sck(vector[17]), .mosi(vector[16]), .miso(miso),
        .cmd(cmd), .addr(addr), .wdata(wdata), .rdata(rdata), .commit(commit)
    );

    integer fd;
    reg [32:0] consumed;
    always @(posedge clk)
        consumed <= {commit, cmd, addr, wdata};

    initial begin
        clk = 0;
        fd = $fopen("stimulus.txt", "r");
        if (!fd) $fatal(1, "Cannot open stimulus.txt");
        while (!$feof(fd)) begin
            if ($fscanf(fd, "%h\n", vector) != 1) $fatal(1, "Invalid vector");
            #50 clk = 1;
            #1;
            // An uncommitted payload, including at the first reset edge,
            // is irrelevant to the consumer.
            $display("%h", {miso, consumed[32], consumed[32] ? consumed[31:0] : 32'b0});
            #49 clk = 0;
        end
        $fclose(fd);
    end
endmodule

`default_nettype wire
