# Control bits [2:0] are unused, CS_n, SCK. Data drives MOSI.
    DRIVE 0b0100 0b0111 # CS high, SCK and MOSI low. Enable all three.
next:
    PULL
    COUNT 8
bit:
    OUT MSB 0b000 [4]   # Assert CS_n, lower SCK and present data together.
    SET 0b001 [3]       # SCK rises at +5. Leave a tick for LOOP.
    LOOP bit            # +9
    SET 0b000 [4]       # Final falling edge at +80.
    SET 0b010           # Release CS_n at +85.
    JMP next
