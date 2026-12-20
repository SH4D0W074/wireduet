# Engine A at 60 MHz, input 0, 115200 baud, 8N1.
# SET holds the unused controls low to span delays longer than 255 ticks.
seek:
    WAIT 0 0 [255]      # Tick 0 at the synchronised start edge.
    SET 0 [3]
    BR 0 1 seek         # 260. Reject a short start pulse.
    COUNT 8 [255]
    SET 0 [255]
    SET 0 [7]
data:
    IN 0 LSB [255]      # First sample at 781, then every 521 ticks.
    SET 0 [255]
    SET 0 [7]
    LOOP data
    BR 0 0 bad_stop     # 4949
    PUSHNB
    JMP seek

bad_stop:
    WAIT 0 1
    JMP seek
