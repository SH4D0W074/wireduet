"""Regenerate docs/uart-spi.svg with python3 -m bridge.waveform."""

from pathlib import Path

from .contract import CLOCK_HZ, check_spi, uart_stimulus
from .demo import Bridge


def waveform():
    bridge = Bridge()
    trace = [bridge.step(rx) for rx in uart_stimulus()]
    check_spi(trace)
    start = next(t for t, (cs, _, _) in enumerate(trace) if not cs)
    end = next(t for t in range(start, len(trace)) if trace[t][0])
    samples = [t for t in range(start, end) if trace[t][1] and not trace[t - 1][1]]
    bits = ''.join(str(trace[t][2]) for t in samples)
    period = samples[1] - samples[0]
    left, right = start - period // 2, end + period // 2

    def x(t):
        return round(120 + 855 * (t - left) / (right - left))

    def path(channel, high):
        def y(t):
            return high if trace[t][channel] else high + 30

        steps = [f'M{x(left)} {y(left)}']
        for t in range(left + 1, right + 1):
            if y(t) != y(t - 1):
                steps.append(f'H{x(t)}V{y(t)}')
        return ''.join(steps) + f'H{x(right)}'

    svg = [f'''<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="326" viewBox="0 0 1000 326"
     role="img" aria-labelledby="title desc" font-family="Arial, sans-serif">
  <title id="title">UART to SPI · 0x{int(bits, 2):02X}</title>
  <desc id="desc">First simulated transfer. CS_n is low from tick {start} to {end}.
    The eight rising SCK edges sample MOSI as {bits}, most significant bit first.</desc>
  <rect x="1" y="1" width="998" height="324" rx="14" fill="#0c1929" stroke="#35485c"/>
  <text x="25" y="39" font-size="25" font-weight="bold" fill="#f4f8ff">UART → SPI · 0x{int(bits, 2):02X}</text>
  <text x="975" y="38" font-size="19" fill="#c6d6e9" text-anchor="end">Mode 0　·　{CLOCK_HZ / period / 1e6:g} MHz　·　MSB first</text>
  <path d="M25 56H975" stroke="#35485c"/>
  <rect x="{x(start)}" y="68" width="{x(end) - x(start)}" height="212" fill="#142a40"/>
  <g font-family="Menlo, Consolas, monospace" font-size="19" font-weight="bold">''']
    for t in [*range(start, end - period, 2 * period), end]:
        us = (t - start) * 1e6 / CLOCK_HZ
        svg.append(f'    <path d="M{x(t)} 68V288" stroke="#3c5066"/>')
        svg.append(f'    <text x="{x(t)}" y="311" fill="#b7cbdf" text-anchor="middle">{us:g}</text>')
    svg.append('    <text x="25" y="311" fill="#b7cbdf">µs</text>')
    svg.append('    <text x="25" y="266" fill="#f4f8ff">Bits</text>')
    for t in samples:
        svg.append(f'    <path d="M{x(t)} 153V243" stroke="#9fb7ce" stroke-dasharray="3 4"/>')
        svg.append(f'    <text x="{x(t)}" y="266" font-size="23" fill="#f4f8ff" text-anchor="middle">{trace[t][2]}</text>')
    channels = [('CS_n', '#ccabff'), ('SCK', '#5fd5ff'), ('MOSI', '#64e6b7')]
    for i, (name, color) in enumerate(channels):
        high = 80 + 58 * i
        svg.append(f'    <text x="25" y="{high + 22}" fill="{color}">{name}</text>')
        svg.append(f'    <path d="{path(i, high)}" fill="none" stroke="{color}" stroke-width="3.5" stroke-linejoin="round"/>')
    for t in samples:
        y = 196 if trace[t][2] else 226
        svg.append(f'    <circle cx="{x(t)}" cy="{y}" r="5" fill="#f4f8ff" stroke="#0c1929" stroke-width="2"/>')
    return '\n'.join([*svg, '  </g>', '</svg>', ''])


if __name__ == '__main__':
    output = Path(__file__).resolve().parents[1] / 'docs' / 'uart-spi.svg'
    output.write_text(waveform(), encoding='utf-8')
