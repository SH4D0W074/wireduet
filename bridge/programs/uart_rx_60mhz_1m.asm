# Engine A at 60 MHz, input 0, 1 Mbaud, 8N1.
seek:
    WAIT 0 0 [29]       # Tick 0 at the synchronised start edge.
    BR 0 1 seek         # 30. Reject a short start pulse.
    COUNT 8 [58]
data:
    IN 0 LSB [58]       # First sample at 90, then every 60 ticks.
    LOOP data
    BR 0 0 bad_stop     # 570
    PUSHNB
    JMP seek

bad_stop:
    WAIT 0 1
    JMP seek
