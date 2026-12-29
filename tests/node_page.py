"""Run an expression of one of the console's scripts under node and read back its JSON."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
NODE = shutil.which("node")


def js(script: str, expression: str) -> Any:
    assert NODE is not None
    done = subprocess.run(
        [NODE, "-e", f"const h=require({json.dumps(str(STATIC / script))});"
                     f"process.stdout.write(JSON.stringify({expression}))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)
