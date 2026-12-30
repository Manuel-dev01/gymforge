"""How a neuron dies: quickly, so that the supervisor can start it again."""

import subprocess
import sys

CRASH = """
from gymforge.cli import app

@app.command("crash")
def crash():
    first, second = ConnectionError("no response"), ConnectionError("could not connect to any endpoint")
    first.__cause__, second.__cause__ = second, first  # the SDK raises such a circle
    raise second

app(["crash"])
"""


def test_an_error_whose_causes_form_a_circle_ends_the_process():
    done = subprocess.run([sys.executable, "-c", CRASH], capture_output=True, text=True, timeout=30)
    assert done.returncode == 1 and "could not connect to any endpoint" in done.stderr


def test_show_break(capsys):
    import runpy
    from pathlib import Path

    runpy.run_path(str(Path(__file__).parent.parent / "scripts/show_break.py"))["main"](7)
    verdicts = [line.split("checker says: ")[1] for line in capsys.readouterr().out.splitlines() if "checker says" in line]
    assert verdicts == ["CORRECT", "CORRECT", "wrong"]
