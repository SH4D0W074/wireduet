# B.data = SDA (pin 1), B.ctrl0 = SCL (pin 2), both open drain.
# B.ctrl1 = NACK pulse (pin 3). A supplies one payload per UART frame.
    TIMEOUT 2000         # 200 us per blocked pin wait at 10 MHz
idle:
    DRIVE 3 7            # Release both lines, NACK low
    WAITRX               # Keep payload queued until the address is accepted
    WAIT 2 1
    WAIT 1 1 [15]
    LDI 0xa0             # Seven-bit target 0x50, write
    DRIVE 2 7 [10]       # START
    CALL send
    BR 1 1 reject
    PULL
    CALL send
    BR 1 1 nack
    JMP stop
reject:
    PULL                 # Drop the rejected payload exactly once
nack:
    DRIVE 7 7 [9]        # Report NACK without driving either bus line high
stop:
    SET 0 [2]            # SCL low first
    DRIVE 0 7 [12]       # Then SDA low
    SET 1
    WAIT 2 1 [8]
    JMP idle             # SDA rises while SCL is high (STOP)
send:
    COUNT 8
bit:
    SET 0 [2]
    OUT MSB 0 [12]       # Change SDA only after SCL has fallen
    SET 1                # Release SCL and wait for actual high
    WAIT 2 1 [5]
    LOOP bit
    SET 0 [2]
    DRIVE 1 7 [12]       # Release SDA for the ninth clock
    SET 1
    WAIT 2 1 [5]
    RET                  # Caller checks ACK while SCL is still high
