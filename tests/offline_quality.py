"""Prepare deterministic tasks and independent acceptance checks without inference.

The self-test runs only the fixed examples generated here. This generator
does not run submissions, provide a sandbox or launch a model.
"""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    base: dict
    control: dict
    check: str
    continuation: str = ""


def grid():
    """A lossless RGB marker grid for a visual coordinate-reading exercise."""
    def block(name, payload):
        return struct.pack(">I", len(payload)) + name + payload + struct.pack(">I", zlib.crc32(name + payload))
    pixels = bytearray()
    for y in range(120):
        pixels.append(0)
        for x in range(160):
            if x % 40 < 2 or y % 40 < 2:
                pixels.extend((20, 20, 20))
            elif (x // 40, y // 40) in ((0, 2), (2, 0), (3, 1)):
                pixels.extend((210, 45, 25))
            else:
                pixels.extend((238, 244, 250))
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">2I5B", 160, 120, 8, 2, 0, 0, 0))
            + block(b"IDAT", zlib.compress(pixels, level=0)) + block(b"IEND", b""))


TASKS = (
    Task("multi-file", "Update both the event parser and the reporter. The event format is kind|payload. "
         "Split only at the first separator. Return an ordered list of payloads for the requested kind.",
         {"events.py": "def parse(row):\n    return row.split('|')\n",
          "report.py": "from events import parse\ndef collect(rows, kind):\n    return [parse(r)[0] for r in rows]\n"},
         {"events.py": "def parse(row):\n    kind, data = row.split('|', 1)\n    return kind, data\n",
          "report.py": "from events import parse\ndef collect(rows, kind):\n    return [v for k, v in map(parse, rows) if k == kind]\n"},
         """from events import parse
from report import collect
assert tuple(parse('a|b|c')) == ('a','b|c')
assert collect(iter(['a|','b|y','a|x|z']), 'a') == ['', 'x|z']
assert collect([], 'a') == []
"""),
    Task("debug", "Fix the sliding retry budget. Negative elapsed time cannot create extra budget. "
         "All attempts share the original absolute deadline.",
         {"budget.py": "def remaining(start, limit, now, attempts):\n    return limit * attempts - now + start\n"},
         {"budget.py": "def remaining(start, limit, now, attempts):\n    return max(0, limit - max(0, now-start))\n"},
         """from budget import remaining
for attempts in (1,3,10):
    assert remaining(5,7,4,attempts) == 7
    assert remaining(5,7,9.5,attempts) == 2.5
    assert remaining(5,7,12,attempts) == 0
    assert remaining(5,7,40,attempts) == 0
"""),
    Task("dependency", "Use the supplied dependency index to emit the dependency-first build order for a root. "
         "Visit siblings in list order, deduplicate diamonds, reject cycles with ValueError and propagate missing keys.",
         {"deps.py": "def direct(index, node):\n    return iter(index[node])\n",
          "build.py": "from deps import direct\ndef order(index, root):\n    return [root, *direct(index, root)]\n"},
         {"build.py": """from deps import direct
def order(index, root):
    active, done, out = set(), set(), []
    def visit(n):
        if n in active:
            raise ValueError('cycle')
        if n in done:
            return
        active.add(n)
        for dep in direct(index, n):
            visit(dep)
        active.remove(n)
        out.append(n)
        done.add(n)
    visit(root)
    return out
"""},
         """from build import order
assert order({'a':['b','c'],'c':['d'],'b':['d'],'d':[]}, 'a') == ['d','b','c','a']
for graph, error in (({'a':['a']}, ValueError), ({'a':['b']}, KeyError)):
    try:
        order(graph, 'a')
    except error:
        pass
    else:
        raise AssertionError()
"""),
    Task("test-repair", "Repair only the test module. Its check(fn) must accept signed addition and reject "
         "subtraction, absolute addition and a constant zero implementation with AssertionError.",
         {"test_sum.py": "def check(fn):\n    assert fn(2, 2) == 5\n"},
         {"test_sum.py": "def check(fn):\n    assert fn(2, 2) == 4\n    assert fn(-4, 1) == -3\n"},
         """from test_sum import check
import operator
check(operator.add)
for mutant in (operator.sub, lambda a,b: abs(a+b), lambda a,b: 0):
    try:
        check(mutant)
    except AssertionError:
        pass
    else:
        raise AssertionError('mutant survived')
"""),
    Task("continuation", "Repair the journal. Include positive, negative and zero entries in insertion order. "
         "The first occurrence of an ID wins. Keep the journal valid across process boundaries.",
         {"journal.py": "def apply(path, rows):\n    path.write_text(str(dict(rows)))\n    return dict(rows)\n"},
         {"journal.py": """import json
def apply(path, rows):
    current = json.loads(path.read_text()) if path.exists() else {}
    for key, value in rows:
        current.setdefault(key, value)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(current))
    tmp.replace(path)
    return current
"""},
         """from journal import apply
import subprocess, tempfile, json
with tempfile.TemporaryDirectory() as d:
    path = Path(d) / 'state.json'
    assert apply(path, [('a', 0), ('a', 8), ('b', -4)]) == {'a':0,'b':-4}
    script = "import sys;sys.path.insert(0,sys.argv[1]);from journal import apply;from pathlib import Path;apply(Path(sys.argv[2]), [('a',5),('c',7)])"
    subprocess.run([sys.executable, '-I', '-B', '-c', script, sys.argv[1], str(path)], check=True, timeout=5)
    assert list(json.loads(path.read_text()).items()) == [('a',0),('b',-4),('c',7)]
""", "Continue with your existing files. Persist valid JSON, use atomic replacement, and preserve previous entries on restart."),
    Task("vision", "Inspect the supplied grid.png. Put red cells into markers.json as [column, row] pairs, "
         "zero-based from the top left in row-major order. No network access.",
         {"grid.png": grid(), "markers.json": "[]\n"}, {"markers.json": "[[2,0],[3,1],[0,2]]\n"},
         """import json
assert json.loads((Path(sys.argv[1]) / 'markers.json').read_bytes()) == [[2,0],[3,1],[0,2]]
"""),
    Task("tool-selection", "Select by exact server and member identity. Return only a uniquely matched enabled "
         "entry permitting direct calls. Return None for a missing or ambiguous identity.",
         {"choose.py": "def select(tools, server, name):\n    return tools[0]['id']\n"},
         {"choose.py": """def select(tools, server, name):
    matches = [r for r in tools if (r['server'], r['name']) == (server, name)]
    if len(matches) == 1 and matches[0].get('enabled') is True and 'direct' in matches[0].get('callers', []):
        return matches[0]['id']
"""},
         """from choose import select
tool = dict(server='a-b', name='read', enabled=True, callers=['direct'], id=2)
other = dict(tool, server='a_b', id=1)
assert select([other,tool], 'a-b', 'read') == 2
for data in ([], [tool,tool], [other], [dict(tool, enabled=False)], [dict(tool, callers=['programmatic'])]):
    assert select(data, 'a-b', 'read') is None
"""),
)


def _write(path, value):
    data = value.encode() if isinstance(value, str) else value
    with path.open("xb") as out:
        out.write(data)
    path.chmod(0o600)
    return hashlib.sha256(data).hexdigest()


def prepare(destination, task):
    destination.mkdir(mode=0o700)
    workspace = destination / "workspace"
    workspace.mkdir(mode=0o700)
    digests = {name: _write(workspace / name, data) for name, data in task.base.items()}
    _write(destination / "prompt.txt", task.prompt + "\n")
    if task.continuation:
        _write(destination / "continuation.txt", task.continuation + "\n")
    _write(destination / "acceptance.py", "from pathlib import Path\nimport sys\nsys.path.insert(0, sys.argv[1])\n" + task.check)
    _write(destination / "manifest.json", json.dumps(digests, sort_keys=True, indent=2) + "\n")
    return workspace


def self_test():
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "TMPDIR") if k in os.environ}
    with tempfile.TemporaryDirectory(prefix="offline-quality-") as directory:
        root = Path(directory)
        env.update(HOME=str(root), USERPROFILE=str(root))
        for task in TASKS:
            destination = root / task.name
            workspace = prepare(destination, task)
            command = [sys.executable, "-I", "-B", "-S", destination / "acceptance.py", workspace]
            for fixed in (False, True):
                if fixed:
                    for name, data in task.control.items():
                        (workspace / name).unlink(missing_ok=True)
                        _write(workspace / name, data)
                result = subprocess.run(command, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                                        capture_output=True, timeout=15)
                if fixed != (result.returncode == 0):
                    raise RuntimeError("Offline control failed for " + task.name)
    return {"synthetic_only": True, "broken_rejected": len(TASKS), "reference_accepted": len(TASKS),
            "model_samples": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", type=Path)
    args = parser.parse_args()
    if args.prepare:
        args.prepare.mkdir(mode=0o700)
        for task in TASKS:
            prepare(args.prepare / task.name, task)
        print("Prepared seven independent workspaces. Keep sibling acceptance files outside the agent sandbox.")
    else:
        print(json.dumps(self_test()))
