"""Every browser script must parse as an ES module: a plain `node --check` once passed a file that killed the rider page."""
import shutil
import subprocess
from pathlib import Path

import pytest

JS = sorted((Path(__file__).resolve().parent.parent / "static").glob("*.js"))


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("path", JS, ids=lambda p: p.name)
def test_parses_as_module(path):
    r = subprocess.run(["node", "--input-type=module", "--check"], input=path.read_text(), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-600:]
