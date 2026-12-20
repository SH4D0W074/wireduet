# Input 0, 115200 baud, 8N1. Offsets are from the synchronised low.
seek:
    WAIT 0 0 [42]       # 0
    BR 0 1 seek         # 43. Reject a short start pulse.
    COUNT 8 [85]        # 44
data:
    IN 0 LSB [85]       # 130, 217, ..., 739
    LOOP data           # One more tick per bit, even on exit.
    BR 0 0 bad_stop     # 826
    PUSHNB              # 827. Drop on full so the next start stays in phase.
    JMP seek

bad_stop:
    WAIT 0 1            # Rearm after the line returns high.
    JMP seek
