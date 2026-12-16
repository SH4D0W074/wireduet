`default_nettype none

// Each physical pin has one selectable owner. Routing is static during run.
// Logical value and direction change together on the engine's DRIVE edge.
module bridge_gpio (
    input  wire        active,
    input  wire [39:0] routes,
    input  wire [7:0]  values,
    input  wire [7:0]  enables,
    output wire [7:0]  pin_out,
    output wire [7:0]  pin_oe
);
    genvar i;
    generate for (i = 0; i < 8; i = i + 1) begin : pad
        wire [4:0] cfg = routes[5*i +: 5];
        wire value = values[cfg[2:0]];
        wire enable = active && cfg[4] && enables[cfg[2:0]];
        // Never present a one to the output buffer in open-drain mode.
        assign pin_out[i] = !cfg[3] && value;
        assign pin_oe[i]  = enable && !(cfg[3] && value);
    end endgenerate
endmodule

`default_nettype wire
