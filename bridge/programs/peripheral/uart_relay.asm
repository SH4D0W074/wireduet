# B: transmit one request on UIO5, receive one reply on UIO6. 8N1 at 10 MHz.
idle:
    DRIVE 1 1
    PULL
    DRIVE 0 1           # Start bit
    COUNT 8 [85]
tx:
    OUT LSB 0 [85]      # 87 ticks per bit including LOOP
    LOOP tx
    DRIVE 1 1           # Stop bit, then idle
    TIMEOUT 4095
seek:
    WAIT 6 0 [42]
    BR 6 1 seek         # Reject a short start pulse
    COUNT 8 [85]
data:
    IN 6 LSB [85]
    LOOP data
    BR 6 0 bad          # Require a high stop bit
    PUSH [60]           # Let the peer finish its stop bit before another TX
    JMP idle
bad:
    WAIT 6 1
    JMP seek
