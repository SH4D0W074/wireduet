# A: mode 0, MSB first. CS_n, SCK, MOSI on UIO0..2, MISO and READY on 3..4.
# Requires register 0x4E enabled. CS_n rising restarts A at idle even in PULL.
idle:
    DRIVE 0 2           # Release MISO, drive READY low
    TIMEOUT 0
    WAIT 0 1
    WAIT 0 0
    TIMEOUT 4095        # Pin waits only
    COUNT 8
rx:
    WAIT 1 1
    IN 2 MSB
    WAIT 1 0
    LOOP rx
    PUSH
    PULL                # Block until B replies
    BR 0 1 idle         # Discard the reply if still deselected
    DRIVE 0 3           # Enable MISO two ticks before READY
    COUNT 8
tx:
    OUT MSB 1           # Present data and raise/hold READY
    WAIT 1 1
    WAIT 1 0
    LOOP tx
    DRIVE 0 2
    WAIT 0 1
    JMP idle
