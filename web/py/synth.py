# SPDX-License-Identifier: Apache-2.0
"""The compiler of sw/quartet/fabric in the browser. It calls Yosys as a program, and here that program is a function."""
import json
from pathlib import Path
import subprocess
import types

from quartet import fabric
from quartet.fabric import frontend


def install(yosys):
    """yosys(arguments, files) -> {"code", "log", "files"}, without waiting: runYosys of @yowasp/yosys."""
    def run(command, cwd, **_):
        files = {path.name: path.read_text() for path in Path(cwd).iterdir() if path.is_file()}
        result = yosys(command[1:], json.dumps(files)).to_py()
        for name, text in result["files"].items():
            (Path(cwd) / name).write_text(text)
        return types.SimpleNamespace(returncode=result["code"], stdout=result["log"], stderr=result["log"])

    frontend.find_yosys = lambda: "yosys"
    frontend.subprocess = types.SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)


def compile_text(text, prove):
    """A JSON text with the 39 words and the report, or with the error and its line."""
    path = Path("/tmp/fabric.v")
    path.write_text(text)
    try:
        image = fabric.compile_file(path, prove=prove)
    except frontend.FabricError as error:
        _, line, message = str(error).split(":", 2)
        return json.dumps({"errors": [{"line": int(line), "text": message.strip()}]})
    return json.dumps({"words": image.words, "report": image.report, "luts": int(image.report.split("/")[0]),
                       "proved": prove})
