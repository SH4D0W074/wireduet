`default_nettype none

// One instruction may issue per enabled tick. The caller supplies the word at pc and
// synchronised pins. FIFO strobes denote committed transfers on this edge.
module bridge_engine #(
    parameter [2:0] IDLE_CONTROLS = 3'b000
) (
    input  wire        clk,
    input  wire        reset,
    input  wire        tick,
    input  wire [15:0] instr,
    input  wire        instr_valid,
    input  wire [7:0]  pins,
    input  wire        rx_valid,
    input  wire [7:0]  rx_data,
    output wire        rx_pop,
    input  wire        tx_ready,
    output wire        tx_push,
    output wire        tx_drop,
    output wire [7:0]  tx_data,
    output reg  [4:0]  pc,
    output reg  [2:0]  controls,
    output reg         data_out,
    output reg  [3:0]  drive_oe,
    output reg         fault,
    output wire        fault_now,
    output wire        timeout_now
);
    localparam [3:0] OP_WAIT = 4'h1, OP_BR   = 4'h2, OP_COUNT = 4'h3,
                     OP_IN   = 4'h4, OP_LOOP = 4'h5, OP_PUSH  = 4'h6,
                     OP_PULL = 4'h7, OP_OUT  = 4'h8, OP_SET   = 4'h9,
                     OP_JMP  = 4'ha, OP_DRIVE = 4'hb, OP_TIMEOUT = 4'hc,
                     OP_LDI  = 4'hd, OP_WAITRX = 4'he;

    reg [7:0] shift;
    reg [7:0] delay;
    reg [4:0] count;  // 0 (inactive) through 16
    reg [4:0] link;   // CALL overwrites the sole return address.
    reg [11:0] timeout_limit, wait_left;

    wire [3:0] op = instr[15:12];
    wire [3:0] arg = instr[11:8];
    wire pin = pins[arg[3:1]];
    wire match_level = pin == arg[0];
    wire branch = op == OP_BR || op == OP_LOOP || op == OP_JMP;
    wire taken = (op == OP_BR && match_level) ||
                 (op == OP_LOOP && count > 1) || op == OP_JMP;

    // Check reserved bits so an out-of-range jump cannot silently wrap.
    reg legal;
    always @* begin
        case (op)
            OP_WAIT, OP_IN, OP_OUT, OP_COUNT, OP_DRIVE, OP_TIMEOUT: legal = 1'b1;
            OP_BR:            legal = instr[7:5] == 0;
            OP_LOOP:          legal = instr[11:5] == 0 && count != 0;
            OP_PUSH:          legal = arg[3:1] == 0;
            OP_PULL, OP_LDI, OP_WAITRX: legal = arg == 0;
            OP_SET:           legal = !arg[3];
            OP_JMP:           legal = ((arg == 0 || arg == 1) && instr[7:5] == 0)
                                      || (arg == 2 && instr[7:0] == 0);
            default:          legal = 1'b0;
        endcase
    end

    wire stalled = (op == OP_WAIT && !match_level) ||
                   ((op == OP_PULL || op == OP_WAITRX) && !rx_valid) ||
                   (op == OP_PUSH && !arg[0] && !tx_ready);
    // A paused engine cannot fault, consume a FIFO word or repeat an offer.
    // Neither cause depends on reset. The pair uses these as synchronous clears.
    assign timeout_now = tick && !fault && delay == 0 && instr_valid && op == OP_WAIT &&
                         !match_level && wait_left == 12'd1;
    assign fault_now = (tick && delay == 0 && (!instr_valid || !legal)) || timeout_now;
    wire issue = tick && !reset && !fault && delay == 0 && !fault_now && !stalled;
    assign rx_pop  = issue && op == OP_PULL;
    // PUSHNB (arg 1) always retires. Only a successful offer reaches the FIFO/CRC.
    assign tx_push = issue && op == OP_PUSH && tx_ready;
    assign tx_drop = issue && op == OP_PUSH && !tx_ready;
    assign tx_data = shift;

    always @(posedge clk) begin
        if (reset) begin
            pc       <= 0;
            shift    <= 0;
            count    <= 0;
            link     <= 0;
            delay    <= 0;
            controls <= IDLE_CONTROLS;
            data_out <= 0;
            drive_oe <= 0;
            timeout_limit <= 0;
            wait_left <= 0;
            fault    <= 0;
        end else if (tick && !fault) begin
            if (delay != 0) begin
                delay <= delay - 1'b1;
            end else if (fault_now) begin
                fault    <= 1;
                controls <= IDLE_CONTROLS;
                data_out <= 0;
                drive_oe <= 0;
            end else if (op == OP_WAIT && !match_level) begin
                if (wait_left != 0) wait_left <= wait_left - 1'b1;
            end else if (!stalled) begin
                if (op == OP_JMP && arg == 2) pc <= link;
                else pc <= taken ? instr[4:0] : pc + 5'd1;
                if (op == OP_JMP && arg == 1) link <= pc + 5'd1;
                if (branch || op == OP_TIMEOUT || op == OP_LDI) delay <= 0;
                else if (op == OP_DRIVE) delay <= {4'd0, instr[3:0]};
                else delay <= instr[7:0];
                case (op)
                    OP_WAIT: wait_left <= timeout_limit;
                    OP_COUNT: count <= {1'b0, arg} + 5'd1;
                    OP_LOOP:  count <= count - 1'b1;
                    OP_IN:    shift <= arg[0] ? {pin, shift[7:1]} : {shift[6:0], pin};
                    OP_PULL:  shift <= rx_data;
                    OP_OUT: begin
                        controls <= arg[2:0];
                        data_out <= arg[3] ? shift[0] : shift[7];
                        shift    <= arg[3] ? {1'b0, shift[7:1]} : {shift[6:0], 1'b0};
                    end
                    OP_SET: controls <= arg[2:0];
                    OP_DRIVE: begin
                        {controls, data_out} <= arg;
                        drive_oe <= instr[7:4];
                    end
                    OP_TIMEOUT: begin
                        timeout_limit <= instr[11:0];
                        wait_left <= instr[11:0];
                    end
                    OP_LDI: shift <= instr[7:0];
                    default: begin end
                endcase
            end
        end
    end
endmodule

`default_nettype wire
