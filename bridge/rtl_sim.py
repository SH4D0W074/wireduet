"""Run file-driven Verilog benches with no generated files in the source tree."""

from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parent
HAS_ICARUS = bool(shutil.which("iverilog") and shutil.which("vvp"))


def simulate(top: str, sources: list[str], stimulus: str, *, waves=None, plusargs=()) -> list[str]:
    if not HAS_ICARUS:
        raise RuntimeError("RTL tests require iverilog and vvp on PATH")
    with tempfile.TemporaryDirectory(prefix="bridge-") as work:
        Path(work, "stimulus.txt").write_text(stimulus)
        subprocess.run(
            ["iverilog", "-g2012", "-Wall", "-Wno-timescale", "-s", top,
             "-o", "sim.vvp", *(str(ROOT / src) for src in sources)],
            cwd=work, check=True, timeout=60,
        )
        cmd = ["vvp", "sim.vvp", *plusargs]
        if waves:
            cmd.append("+waves")
        result = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError(f"{top} simulation failed\n{result.stdout[-1000:]}")
        if waves:
            shutil.copyfile(Path(work, "trace.vcd"), waves)
        return [line for line in result.stdout.splitlines() if not line.startswith("VCD info:")]
