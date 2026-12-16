# B: return the old byte, then store the current request. UART pins released.
    LDI 0xA5
again:
    WAITRX              # Preserve the old byte and leave the new one queued
    COUNT 7 [6]         # 7 + 7 * (255 + 1) = 1799 ticks before PUSH
pause:
    WAITRX [254]
    LOOP pause
    PUSH
    PULL
    JMP again
