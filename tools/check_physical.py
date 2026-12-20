"""Check a WireDuet LibreLane run through OpenROAD.STAPostPNR."""

import argparse
import json
import math
from pathlib import Path
import re


CORNERS = ("nom_slow_1p08V_125C", "nom_typ_1p20V_25C", "nom_fast_1p32V_m40C")
ELECTRICAL = ("fanout", "slew", "cap")
ROUTE_CHECKS = (
    "route__drc_errors",
    "route__antenna_violation__count",
    "antenna__violating__nets",
    "antenna__violating__pins",
    "design__critical_disconnected_pin__count",
    "design__power_grid_violation__count",
)


def check(run):
    sta, = run.glob("*-openroad-stapostpnr")
    metrics = json.loads((sta / "state_out.json").read_text())["metrics"]
    errors = []

    def metric(name, corner=None):
        key = name if corner is None else f"{name}__corner:{corner}"
        value = metrics[key]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"Invalid {key} = {value!r}")
        return value

    print("## WireDuet post-route diagnostics")
    print("\nThe full GDS, DRC, LVS and Tiny Tapeout precheck workflow is still required.\n")
    print("| Corner | Setup (ns) | Hold (ns) | Fanout violations | Slew violations | Cap violations |")
    print("| --- | ---: | ---: | ---: | ---: | ---: |")
    for corner in CORNERS:
        report = (sta / corner / "checks.rpt").read_text()
        setup = metric("timing__setup__ws", corner)
        hold = metric("timing__hold__ws", corner)
        counts = [metric(f"design__max_{kind}_violation__count", corner) for kind in ELECTRICAL]
        print(f"| {corner} | {setup:+.4f} | {hold:+.4f} | {counts[0]} | {counts[1]} | {counts[2]} |")
        for kind, count in zip(ELECTRICAL, counts):
            reported = re.search(rf"max {kind} violation count\s+(\d+)", report)
            if not reported or int(reported[1]) != count:
                errors.append(f"{corner} missing or inconsistent {kind} report")
        for line in report.splitlines():
            if "(VIOLATED)" in line:
                errors.append(f"{corner} {' '.join(line.split())}")

    # The cut-off precedes LibreLane's late checkers. Require both the
    # aggregate and individual corner values, including failing endpoints.
    for corner in (None, *CORNERS):
        for kind in ("setup", "hold"):
            if metric(f"timing__{kind}__ws", corner) < 0 or metric(f"timing__{kind}_vio__count", corner):
                errors.append(f"{corner or 'overall'} {kind} timing failed")
        if metric("timing__unannotated_net_filtered__count", corner):
            errors.append(f"{corner or 'overall'} incomplete parasitic annotation")
        for kind in ELECTRICAL:
            if metric(f"design__max_{kind}_violation__count", corner):
                errors.append(f"{corner or 'overall'} max {kind} exceeded")

    print()
    for name in ROUTE_CHECKS:
        count = metric(name)
        print(f"- {name} = {count}")
        if count:
            errors.append(f"{name} = {count}")
    print(f"\n{metric('design__instance__count__stdcell'):,} cells, "
          f"{metric('design__instance__utilization'):.2%} core utilization, "
          f"{metric('route__wirelength') / 1000:.2f} mm of wire, {metric('route__vias'):,} vias.")
    if errors:
        print("\n### Failed checks\n")
        for error in errors:
            print(f"- {error}")
    return bool(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="LibreLane run directory, e.g. runs/wokwi")
    args = parser.parse_args()
    try:
        raise SystemExit(int(check(args.run)))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        print(f"\n**Incomplete physical verification** — {exc}")
        raise SystemExit(2)
