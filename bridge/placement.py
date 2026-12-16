"""Render the final WireDuet DEF and netlist with python3 -m bridge.placement PATH_TO_FINAL."""

import argparse
from collections import defaultdict
from itertools import pairwise, takewhile
import json
from pathlib import Path
import re


KEY = {
    "a": ("#66e6be", "Engine A program store"),
    "b": ("#ffbd68", "Engine B program store"),
    "reg": ("#dfadff", "Other flip-flops"),
    "logic": ("#829dbb", "Logic and support cells"),
}


def netlist(path):
    """Identify flip-flops by the net on Q, including the validity flags."""
    cells = {}
    stores = {"a": set(), "b": set()}
    for master, name, ports in re.findall(
        r"^\s*sg13cmos5l_(\w+) (\S+) \(([^;]+)\);", path.read_text(), re.M
    ):
        q = re.search(r"\.Q\(\s*\\?(\S+?)\s*\)", ports)
        group = "reg" if q else "logic"
        if q and q[1].startswith("pair.store_"):
            prefix, net = q[1].rsplit(".", 1)
            group = prefix.removeprefix("pair.store_")
            stores[group].add(net)
        cells[name] = (master, group)
    expected = {f"words[{i}][{j}]" for i in range(32) for j in range(16)}
    expected.update(f"loaded[{i}]" for i in range(32))
    if any(bits != expected for bits in stores.values()):
        raise ValueError("Expected 512 instruction bits and 32 validity bits per store")
    return cells


def placement(final):
    design, = (final / "def").glob("*.def")
    cells = netlist(final / "nl" / f"{design.stem}.nl.v")
    with design.open() as stream:
        text = "".join(takewhile(lambda line: not line.startswith("END COMPONENTS"), stream))
    units = int(re.search(r"UNITS DISTANCE MICRONS (\d+)", text)[1])
    w, h = map(int, re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", text).groups())
    rows = re.findall(r"^ROW \S+ \S+ (\d+) (\d+) \w+ DO (\d+) BY 1 STEP (\d+) 0", text, re.M)
    left, base, sites, pitch = map(int, rows[0])
    height = int(rows[1][1]) - base
    right = left + sites * pitch
    occupants = defaultdict(list)
    for name, master, x, y in re.findall(
        r"^ +- (\S+) sg13cmos5l_(\w+) .*?PLACED \( (\d+) (\d+) \)", text, re.M
    ):
        occupants[int(y)].append((int(x), name, master))
    total = sum(map(len, occupants.values()))
    if total != int(re.search(r"^COMPONENTS (\d+)", text, re.M)[1]) or len(occupants) != len(rows):
        raise ValueError("Incomplete DEF placement")

    paths = {group: [] for group in KEY}
    widths = {}
    area = 0
    for i, spec in enumerate(rows):
        y = base + height * i
        row = sorted(occupants[y])
        if tuple(map(int, spec)) != (left, y, sites, pitch) or row[0][0] != left:
            raise ValueError(f"Unexpected row geometry at {y}")
        # Keep fillers until each right edge is known. Every instance of the
        # same master must imply the same positive integral number of sites.
        row.append((right, "", ""))
        for (x, name, master), (end, _, _) in pairwise(row):
            dx = end - x
            if dx <= 0 or dx % pitch or widths.setdefault(master, dx) != dx:
                raise ValueError(f"Inconsistent width for {master} at {x}, {y}")
            if master.startswith(("fill_", "decap_")):
                continue
            model, group = cells.pop(name)
            if model != master or end > w * 0.45 or y < h * 0.16:
                raise ValueError(f"Check {name} against netlist and legend clearance")
            area += dx * height
            paths[group].append(f"M{x} {y}h{dx}v{height}H{x}Z")

    # Cross-check the inferred widths against the independent OpenROAD totals.
    metrics = json.loads((final / "metrics.json").read_text())
    count = sum(map(len, paths.values()))
    utilization = area / (sites * pitch * height * len(rows))
    if (cells or count != metrics["design__instance__count__stdcell"]
            or count - len(paths["logic"]) != metrics["design__instance__count__class:sequential_cell"]
            or round(area / units**2) != metrics["design__instance__area__stdcell"]
            or round(utilization, 6) != metrics["design__instance__utilization"]):
        raise ValueError("DEF, netlist and cell metrics disagree")
    print(f"{count:,} cells, {total - count:,} omitted, {area / units**2:,.4f} µm²")
    return paths, w, h, units, count, utilization


def render(final):
    paths, w, h, units, count, utilization = placement(final)
    scale = 1152 / w
    height = scale * h
    svg = [f'''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="560" viewBox="0 0 1200 560"
     role="img" aria-labelledby="title desc" font-family="Arial, sans-serif">
  <title id="title">WireDuet · final cell placement</title>
  <desc id="desc">Full block at uniform scale. The orange program store B is left of the
    green store A. Other registers are purple. Logic and support cells are blue.</desc>
  <rect x="1" y="1" width="1198" height="558" rx="16" fill="#0c1929" stroke="#35485c"/>
  <text x="24" y="42" font-size="28" font-weight="bold" fill="#f4f8ff">WireDuet · final cell placement</text>
  <text x="1176" y="41" font-size="22" fill="#c6d6e9" text-anchor="end">IHP CMOS5L　·　{w/units:,.2f} × {h/units:.2f} µm</text>
  <rect x="24" y="62" width="1152" height="{height:.4f}" fill="#07121f" stroke="#4a6178"/>
  <g transform="translate(24 {62+height:.4f}) scale({scale:.12f} {-scale:.12f})" stroke="#07121f" stroke-width="260">''']
    for group, cells in paths.items():
        svg.append(f'    <path fill="{KEY[group][0]}" d="{"".join(cells)}"/>')
    svg.append(f'''  </g>
  <path d="M56 496v8h{200*units*scale:.4f}v-8" stroke="#c6d6e9" stroke-width="2" fill="none"/>
  <text x="{56+100*units*scale:.2f}" y="486" text-anchor="middle" fill="#c6d6e9" font-size="21">200 µm</text>
  <g fill="#ebf3fc">
    <text x="615" y="151" font-size="29" font-weight="bold">{count:,} cells</text>
    <text x="1120" y="151" font-size="22" text-anchor="end">{utilization:.2%} of core area</text>
    <path d="M615 174H1120M615 397H1120" stroke="#35485c"/>''')
    for i, (group, (color, label)) in enumerate(KEY.items()):
        y = 219 + i * 50
        svg.append(f'''    <rect x="615" y="{y-17}" width="18" height="18" rx="3" fill="{color}"/>
    <text x="651" y="{y}" font-size="23">{label}</text>
    <text x="1120" y="{y}" font-size="23" text-anchor="end">{len(paths[group]):,}</text>''')
    svg.append('''  </g>
  <g font-size="20" fill="#b7cbdf">
    <text x="615" y="436">Each store has 512 program bits and 32 valid bits.</text>
    <text x="615" y="468">Filler cells, decaps and routing are omitted.</text>
  </g>
</svg>
''')
    return "\n".join(svg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("final", type=Path, help="LibreLane final directory")
    Path(__file__).with_suffix(".svg").write_text(render(parser.parse_args().final), encoding="utf-8")
