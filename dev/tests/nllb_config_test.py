#!/usr/bin/env python3
"""
nllb_config_test.py — B-241, B-242: the speed test's result is saved and used
Run:  python3 dev/tests/nllb_config_test.py [another source/ folder]

source/config/ is not in the repository, so a new install does not have it. This
runs the real scripts from a copy without that folder. The NLLB packages are
replaced by small stand-ins, so neither they nor the model is needed.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SRC  = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "source"
_pass = _fail = 0


def check(ok, label, detail=""):
    global _pass, _fail
    if ok:
        _pass += 1
        print(f"  ok   {label}")
    else:
        _fail += 1
        print(f"  FAIL {label}")
        if detail:
            print("       " + str(detail).strip()[-400:])


# Stand-in for ctranslate2: two threads for one job is made the fastest.
CT2 = '''
import os, time
class Translator:
    def __init__(self, *a, inter_threads=1, intra_threads=1, **k):
        if os.environ.get("NLLB_BROKEN"):
            raise RuntimeError("this CPU is not supported")
        self.wait = 0.001 if (inter_threads, intra_threads) == (1, 2) else 0.05
    def translate_batch(self, *a, **k):
        time.sleep(self.wait)
'''
SPM = '''
class SentencePieceProcessor:
    def Load(self, path): pass
    def Encode(self, s, out_type=str): return list(s)
'''
# Starts the real server with a stand-in translator that answers with the
# settings it was given.
SERVE = '''
import json, sys, threading, time, urllib.request
sys.path.insert(0, "source/scripts")
import corpus_annotate as ca
class Backend:
    def __init__(self, **k): self.k = k
    def __getattr__(self, name):
        return lambda x, *a, **k: [json.dumps(self.k)] * len(x) if isinstance(x, list) else json.dumps(self.k)
ca.NLLBBackend = Backend
port = int(sys.argv[1])
sys.argv = ["corpus_annotate.py", "--serve", "--port", str(port)]
threading.Thread(target=ca.main, daemon=True).start()
body = json.dumps({"text": "x", "source_lang": "tur", "target_lang": "eng"}).encode()
for _ in range(50):
    try:
        r = urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{port}/translate", body, {"Content-Type": "application/json"}), timeout=5)
        print("ANSWER " + json.loads(r.read())["translation"]); break
    except urllib.error.URLError as exc:
        if hasattr(exc, "read"): print("ERROR", exc.read()); break
        time.sleep(0.1)
'''

tmp = Path(tempfile.mkdtemp(prefix="lingcot-config-"))
try:
    app = tmp / "LingCoT"
    shutil.copytree(SRC, app / "source", ignore=shutil.ignore_patterns(
        "config", "models", "__pycache__", "*.html", "*.css"))
    nllb = app / "source" / "models" / "nllb"
    (nllb / "nllb-200-test").mkdir(parents=True)
    (nllb / "flores200_sacrebleu_tokenizer_spm.model").write_text("x")
    stubs = tmp / "stubs"
    stubs.mkdir()
    (stubs / "ctranslate2.py").write_text(CT2)
    (stubs / "sentencepiece.py").write_text(SPM)
    (stubs / "serve.py").write_text(SERVE)
    folder = app / "source" / "config"
    config = folder / "annotator_config.json"

    env = dict(os.environ, HOME=str(tmp), PYTHONPATH=str(stubs), PYTHONIOENCODING="utf-8",
               LINGCOT_WORKSPACE=str(tmp / "data"), LINGCOT_LOG_DIR=str(tmp / "logs"))

    def run(*args, **extra):
        return subprocess.run([sys.executable, *args], cwd=str(app), env=dict(env, **extra),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=60, encoding="utf-8")

    print("\n1 · the speed test on a new install")
    check(not folder.exists(), "the copy starts without source/config/")
    r = run("source/scripts/corpus_optimize.py")
    check(r.returncode == 0, "it finishes, exit code 0", r.stdout)
    saved = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    best = saved.get("nllb", {})
    check((best.get("inter_threads"), best.get("intra_threads")) == (1, 2)
          and saved.get("default_translator") == "nllb",
          "the fastest setting is saved, with NLLB as the translator", saved)
    r = run("source/scripts/corpus_optimize.py")
    check(r.returncode == 0 and config.exists(), "a second run replaces the file", r.stdout)

    print("\n2 · a speed test that fails")
    folder.mkdir(exist_ok=True)
    config.write_text('{"mine": 1}')
    r = run("source/scripts/corpus_optimize.py", NLLB_BROKEN="1")
    check(r.returncode != 0, "the exit code says so", r.stdout)
    check(config.read_text() == '{"mine": 1}', "the settings already there are unchanged")

    print("\n3 · the default settings setup.py writes")
    shutil.rmtree(folder)
    code = "import sys; sys.path.insert(0, 'source'); import setup; print('WROTE', setup.write_default_config())"
    r = run("-c", code)
    check("WROTE True" in r.stdout and config.exists(), "they are written without source/config/", r.stdout)

    print("\n4 · the app's translation server")
    folder.mkdir(exist_ok=True)
    want = {"compute_type": "int8", "inter_threads": 3, "intra_threads": 4, "beam_size": 5}
    config.write_text(json.dumps({"nllb": want, "default_translator": "nllb"}))
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    r = run(str(stubs / "serve.py"), str(port))
    line = [x for x in r.stdout.splitlines() if x.startswith("ANSWER ")]
    got = json.loads(line[0][7:]) if line else {}
    check({k: got.get(k) for k in want} == want, "it uses the saved settings", got or r.stdout)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{_pass} passed, {_fail} failed\n")
sys.exit(1 if _fail else 0)
