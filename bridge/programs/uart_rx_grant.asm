# A.data on UIO4 grants ONE 8N1 frame. The sender must wait for a
# fresh grant after each frame, even if its next byte is already ready.
seek:
    DRIVE 1 1
    WAIT 0 0 [41]       # 0. Offsets from synchronised start at 115200 baud.
    DRIVE 0 1           # 42. Keep grant low through any blocked PUSH.
    BR 0 1 seek         # 43. Reject a short start pulse.
    COUNT 8 [85]        # 44
data:
    IN 0 LSB [85]       # 130, 217, ..., 739
    LOOP data
    BR 0 0 bad_stop     # 826
    PUSH                # 827. Hold this byte until there is space.
    JMP seek

bad_stop:
    WAIT 0 1
    JMP seek
