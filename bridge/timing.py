"""Compare register-to-register setup paths in flattened IHP Yosys JSON.

Use the maximum tabulated delay for each transition of every Liberty arc,
including clock-to-Q and setup. Keep rise/fall polarity but allow all 'when'
conditions. This pessimism within the tables cannot bound delays outside
their slew/load range. Compare nominal sink pin capacitance with output limits
separately. No wire delay, clock skew, hold, I/O or reset analysis.
Use a physical flow and proper STA for timing closure.
"""

import argparse
from collections import Counter
from functools import cache
from graphlib import TopologicalSorter
import json
from pathlib import Path
import re


# For (rising, falling) output edges, indicate the possible input edges.
POLARITIES = {'positive_unate': [(0, 1)], 'negative_unate': [(1, 0)],
              'non_unate': [(0, 1), (1, 0)]}


def groups(text, kind):
    """Read same-indent brace groups in the IHP standard-cell Liberty format."""
    pattern = rf'^( +){kind}\s*\((.*?)\) *\{{(.*?)^\1\}}'
    for match in re.finditer(pattern, text, re.MULTILINE | re.DOTALL):
        yield match[2].strip(' "'), match[3]


def attribute(text, key):
    match = re.search(rf'\b{key}\s*:\s*"?([\w.]+)"?\s*;', text)
    if not match:
        raise ValueError(f"missing Liberty attribute {key}")
    return match[1]


def maximum(arc, kind):
    tables = list(groups(arc, kind))
    if len(tables) != 1:
        raise ValueError(f"expected one {kind} table per timing arc")
    table = tables[0][1]

    def numbers(field):
        match = re.search(rf'\b{field}\s*\(([^)]*)\)', table)
        if not match:
            raise ValueError(f"missing {field} in {kind}")
        return [float(x) for x in match[1].replace('"', '').replace('\\', '').split(',')]

    data = numbers('values')
    if len(data) != len(numbers('index_1')) * len(numbers('index_2')):
        raise ValueError(f"incomplete {kind} table")
    return max(data)


def library(path):
    text = path.read_text()
    if attribute(text, 'time_unit') != '1ns' or not re.search(r'capacitive_load_unit\s*\(1,\s*pf\)', text):
        raise ValueError("expected Liberty times in ns and capacitances in pF")
    cells = dict(groups(text, 'cell'))

    @cache
    def model(name):
        pins = dict(groups(cells[name], 'pin'))
        inputs = {p: float(attribute(body, 'capacitance')) for p, body in pins.items()
                  if attribute(body, 'direction') == 'input'}
        output, = pins.keys() - inputs.keys()
        limit = float(attribute(pins[output], 'max_capacitance'))

        def arcs(pin, kind, sources):
            seen = set()
            tables = (('rise_constraint', 'fall_constraint') if kind == 'setup_rising'
                      else ('cell_rise', 'cell_fall'))
            for _, arc in groups(pins[pin], 'timing'):
                if attribute(arc, 'timing_type') != kind:
                    continue
                src = attribute(arc, 'related_pin')
                seen.add(src)
                yield src, arc, tuple(maximum(arc, table) for table in tables)
            if seen != sources:
                raise ValueError(f"{name}.{pin} missing or unexpected {kind} arcs")

        def clock_arc(pin, kind):
            pairs = [pair for _, _, pair in arcs(pin, kind, {'CLK'})]
            return tuple(map(max, zip(*pairs)))

        if name.startswith('sg13cmos5l_dfrbpq_'):
            return output, inputs, limit, clock_arc('Q', 'rising_edge'), clock_arc('D', 'setup_rising')
        delays = {}
        for src, arc, pair in arcs(output, 'combinational', inputs.keys()):
            for polarity in POLARITIES[attribute(arc, 'timing_sense')]:
                for edge, delay in enumerate(pair):
                    key = src, polarity[edge], edge
                    delays[key] = max(delays.get(key, delay), delay)
        return output, inputs, limit, delays, None

    return model


def estimate(path, model, period):
    modules = json.loads(path.read_text())['modules']
    top, = [m for m in modules.values() if int(m['attributes'].get('top', '0'), 2)]
    inputs = {b for p in top['ports'].values() if p['direction'] == 'input' for b in p['bits']}
    driven = inputs | {'0', '1'}
    clocks, endpoints, gates, arrival = set(), [], {}, {}
    loads, limits = Counter(), {}
    for cell in top['cells'].values():
        if cell['type'] == '$scopeinfo':
            continue
        output, caps, limit, delays, setup = model(cell['type'])
        conn = cell['connections']
        if set(conn) != caps.keys() | {output} or any(len(bits) != 1 for bits in conn.values()):
            raise ValueError(f"unexpected connections for {cell['type']}")
        net = {pin: bits[0] for pin, bits in conn.items()}
        out = net[output]
        if out in driven:
            raise ValueError(f"multiple drivers on net {out}")
        driven.add(out)
        limits[out] = limit
        for pin, cap in caps.items():
            loads[net[pin]] += cap
        if setup:
            clocks.add(net['CLK'])
            endpoints.append((net['D'], out, setup))
            for edge in (0, 1):
                arrival[out, edge] = delays[edge], 0, out
        else:
            for edge in (0, 1):
                fanin = gates[out, edge] = {}
                for (src, i, j), delay in delays.items():
                    if j == edge:
                        key = net[src], i
                        fanin[key] = max(fanin.get(key, delay), delay)
    if len(clocks) != 1 or not clocks <= inputs:
        raise ValueError("expected a single primary clock")

    # Only paths that start at a register carry an arrival time.
    for node in TopologicalSorter(gates).static_order():
        if node[0] not in driven:
            raise ValueError(f"undriven net {node[0]}")
        if node in gates:
            paths = [(arrival[src][0] + delay, arrival[src][1] + 1, arrival[src][2])
                     for src, delay in gates[node].items() if src in arrival]
            if paths:
                arrival[node] = max(paths)

    paths = []
    for data, q, setup in endpoints:
        if data not in driven:
            raise ValueError(f"undriven D net {data}")
        for edge in (0, 1):
            if (data, edge) in arrival:
                delay, depth, start = arrival[data, edge]
                paths.append((delay + setup[edge], depth, start, q))
    if not paths:
        raise ValueError("no register-to-register paths")
    delay, depth, start, end = max(paths)
    names = {}
    for name, net in sorted(top['netnames'].items(), key=lambda item: item[1]['hide_name']):
        for i, bit in enumerate(net['bits']):
            names.setdefault(bit, name if len(net['bits']) == 1 else f"{name}[{i}]")
    print(f"{path.name}: {len(endpoints)} flops, {delay:.3f} ns estimate including setup, "
          f"{period - delay:+.3f} ns vs {period:g} ns")
    print(f"  {names.get(start, start)} -> {depth} combinational cells -> {names.get(end, end)}")
    excess = [bit for bit, limit in limits.items() if loads[bit] > limit]
    if excess:
        bit = max(excess, key=lambda n: loads[n] / limits[n])
        print(f"  WARNING: pin loads exceed max_capacitance on {len(excess)} cell outputs. "
              f"Worst: {names.get(bit, bit)} at {loads[bit]:.3f} pF vs {limits[bit]:.3f} pF.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('liberty', type=Path)
    parser.add_argument('netlists', nargs='+', type=Path)
    parser.add_argument('--period', type=float, default=100, help='target in ns (default 100)')
    args = parser.parse_args()
    print(f"{args.liberty.name}: table maxima, ideal clock, no wires. Pre-layout estimate only.")
    try:
        model = library(args.liberty)
        for path in args.netlists:
            estimate(path, model, args.period)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(f"unsupported or incomplete input: {exc}")
