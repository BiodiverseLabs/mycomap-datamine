"""The server and the build run these with `python -I`, which doesn't look in the script's own folder for the modules beside it."""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.mark.parametrize("script", ["chimeras", "ecology", "from_genbank", "genbank_release", "place_data", "place_names", "refresh", "shelves", "study_lists", "update_specimens", "without_runs"])
def test_a_script_finds_its_modules_in_isolated_mode(script):
    run = subprocess.run([sys.executable, "-I", f"{HERE}/../{script}.py"], capture_output=True, text=True)
    assert "ModuleNotFoundError" not in run.stderr
