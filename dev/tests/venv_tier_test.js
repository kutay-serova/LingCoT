#!/usr/bin/env node
/* =============================================================================
   venv_tier_test.js, setup must never remove what a previous setup installed
   Run:  node dev/tests/venv_tier_test.js
   =============================================================================
   B-025. `uv sync` is EXACT by default: it deletes every package outside the
   resolved set for the extras it is handed. `setup.command` runs build_env.py
   with no --tier, so tier defaulted to "minimal" and the sync silently removed
   the user's nllb AND pdf packages, offline translation and PDF export both
   stopped working while the 601 MB NLLB model sat on disk with nothing able to
   load it. Nothing was logged: from uv's point of view the sync succeeded.

   The tiers were also mutually exclusive, so even `--tier pdf` would have
   removed the nllb packages. They are additive now.

   B-238: PDF export moved into the base install, so nllb is the only extra.
   `--tier pdf` is still accepted, as minimal, and no sync may ask uv for the
   removed `pdf` extra, which uv rejects.

   This guard EXECUTES build_env.py rather than reading it. An earlier guard in
   this project asserted a function was "defined and called" and was worthless
   because nothing ran the file; reading source cannot tell you what a command
   line will actually contain.
   ============================================================================= */

const path = require('path');
const fs   = require('fs');
const { execFileSync } = require('child_process');

const { ROOT, SRC } = require('./_source.js');
const BE   = path.join(ROOT, 'source', 'build_env.py');

let pass = 0, fail = 0;
const check = (ok, label, detail) => {
  if (ok) { pass++; console.log(`  ok   ${label}`); }
  else    { fail++; console.log(`  FAIL ${label}`); if (detail) console.log(detail); }
};

const probe = `
import json, sys, importlib.util as ilu, tempfile, pathlib, shutil
sys.path.insert(0, ${JSON.stringify(path.join(ROOT, 'source'))})
spec = ilu.spec_from_file_location('be', ${JSON.stringify(BE)})
be = ilu.module_from_spec(spec)
try: spec.loader.exec_module(be)
except SystemExit: pass

# Call through a shim so a pre-fix build_env (no extras kwarg) still produces a
# command to inspect. Otherwise the guard reports "could not load" instead of
# naming the actual defect, which is far less useful when it fires.
def cmd(tier, extras):
    try:
        return be._uv_sync_cmd('uv', tier, False, extras=extras)
    except TypeError:
        out['legacy_signature'] = True
        return be._uv_sync_cmd('uv', tier, False)

out = {}
out['minimal_nothing'] = cmd('minimal', set())
out['minimal_nllb']    = cmd('minimal', {'nllb'})
out['nllb_again']      = cmd('nllb', {'nllb'})
out.setdefault('legacy_signature', False)
sys.argv = ['build_env.py', '--tier', 'pdf']
out['pdf_alias'] = be.parse_args().tier

if not hasattr(be, 'detect_installed_extras'):
    out['detected'] = None
    out['detected_empty'] = None
    print(json.dumps(out)); raise SystemExit(0)

# Detection must actually look at disk, not return a constant.
with tempfile.TemporaryDirectory() as td:
    sp = pathlib.Path(td) / 'lib' / 'python3.13' / 'site-packages'
    sp.mkdir(parents=True)
    (sp / 'fpdf').mkdir()
    (sp / 'ctranslate2').mkdir()
    be.VENV_DIR = pathlib.Path(td)
    out['detected'] = sorted(be.detect_installed_extras())
    for d in ('fpdf', 'ctranslate2'):
        shutil.rmtree(sp / d)
    out['detected_empty'] = sorted(be.detect_installed_extras())
print(json.dumps(out))
`;

let r = null, err = '';
try { r = JSON.parse(execFileSync('python3', ['-c', probe], { encoding: 'utf8' }).trim()); }
catch (e) { err = String(e.stderr || e.message).trim().split('\n').slice(-3).join('\n         '); }

check(r !== null, 'build_env.py loads and exposes the sync builder', `         ${err}`);
if (!r) { console.log(`\n${pass} passed, ${fail} failed\n`); process.exit(1); }

console.log('\na sync never removes what it did not install\n');
{
  check(r.minimal_nothing.includes('--inexact'),
        '--inexact is always passed',
        '         without it, `uv sync` deletes every package outside the resolved\n'
        + '         set — which is exactly how B-025 wiped two tiers');
  for (const k of ['minimal_nllb', 'nllb_again'])
    check(r[k].includes('--inexact'), `--inexact present for ${k}`);
}

console.log('\ninstalled extras survive a lower-tier run');
{
  const kept = r.minimal_nllb.join(' ');
  check(kept.includes('--extra nllb'),
        'tier=minimal with nllb installed keeps nllb',
        `         got: ${kept}\n`
        + '         → setup.command passes no --tier; if this drops the extra,\n'
        + '           running setup UNINSTALLS offline translation');

  const all = [r.minimal_nothing, r.minimal_nllb, r.nllb_again].map(c => c.join(' '));
  check(all.every(c => !c.includes('--extra pdf')),
        'no sync asks for the removed pdf extra (B-238)',
        `         got: ${all.join(' | ')}`);
  check(r.pdf_alias === 'minimal',
        '--tier pdf is accepted and runs as minimal (B-238)',
        `         got: ${r.pdf_alias}`);

  const pp = fs.readFileSync(path.join(ROOT, 'pyproject.toml'), 'utf8');
  const deps = pp.slice(pp.indexOf('dependencies = ['), pp.indexOf(']', pp.indexOf('dependencies = [')));
  check(/"fpdf2/.test(deps) && /"python-bidi/.test(deps) && !/^pdf\s*=\s*\[/m.test(pp),
        'fpdf2 and python-bidi are base dependencies, and there is no pdf extra (B-238)');
}

console.log('\nthe nllb extra runs the model and does not convert it (B-240)');
{
  // Read through build_env.py's own parser: it is what the pip route installs from.
  const extra = JSON.parse(execFileSync('python3', ['-c', `
import json, sys, importlib.util as ilu
sys.path.insert(0, ${JSON.stringify(path.join(ROOT, 'source'))})
spec = ilu.spec_from_file_location('be', ${JSON.stringify(BE)})
be = ilu.module_from_spec(spec); spec.loader.exec_module(be)
print(json.dumps({'deps': be._parse_deps_from_pyproject()[1].get('nllb', []),
                  'checked': [c[0] for c in getattr(be, '_NLLB_CHECKS', [])]}))
`], { encoding: 'utf8' }).trim());
  const names = [...new Set(extra.deps.map(d => d.split(/[<>=;\s]/)[0]))].sort();
  check(names.join() === 'ctranslate2,numpy,sentencepiece',
        'the extra is ctranslate2, numpy and sentencepiece', `         got: ${names.join(', ')}`);
  check([...extra.checked].sort().join() === names.join(),
        'and --check looks for exactly those', `         got: ${extra.checked.join(', ')}`);
  const markers = extra.deps.filter(d => d.includes(';'));
  check(markers.length === 3 && markers.every(d => /"[^"]+"\)?$/.test(d)),
        'every version marker keeps its closing quote through the parser', `         got: ${markers.join(' | ')}`);
  // Without uv, pip must not pick a version it would have to compile. Both pip
  // paths are run with subprocess stubbed, and the commands they build are read.
  const pip = JSON.parse(execFileSync('python3', ['-c', `
import contextlib, io, json, sys, types, importlib.util as ilu
sys.path.insert(0, ${JSON.stringify(path.join(ROOT, 'source'))})
spec = ilu.spec_from_file_location('be', ${JSON.stringify(BE)})
be = ilu.module_from_spec(spec); spec.loader.exec_module(be)
cmds = []
be.subprocess = types.SimpleNamespace(run=lambda c, **k: cmds.append([str(x) for x in c]) or types.SimpleNamespace(returncode=0))
be.find_uv = lambda: None
be.detect_installed_extras = lambda: set()
with contextlib.redirect_stdout(io.StringIO()):
    be.create_venv_pip('nllb'); be.sync_existing_venv('nllb')
print(json.dumps([c for c in cmds if any(a.startswith('sentencepiece') for a in c)]))
`], { encoding: 'utf8' }).trim());
  check(pip.length === 2 && pip.every(c => c.includes('--prefer-binary')),
        'both pip paths prefer a version with a ready-made build', `         got: ${JSON.stringify(pip)}`);
  const lock = fs.readFileSync(path.join(ROOT, 'uv.lock'), 'utf8');
  const heavy = ['torch', 'transformers', 'huggingface-hub', 'tokenizers'].filter(n => lock.includes(`name = "${n}"`));
  check(heavy.length === 0, 'uv.lock holds no conversion packages', `         found: ${heavy.join(', ')}`);
}

console.log('\ndetection actually looks at disk');
{
  check(r.detected !== null,
        'detect_installed_extras() exists',
        '         without it nothing can know what a re-run would delete');
  if (r.detected !== null) {
    check(JSON.stringify(r.detected) === JSON.stringify(['nllb']),
          'marker packages on disk are detected as their extras; fpdf is base, not an extra',
          `         got ${JSON.stringify(r.detected)}, expected ["nllb"]`);
    check(r.detected_empty.length === 0,
          'an empty site-packages detects nothing — the check is not a constant',
          `         got ${JSON.stringify(r.detected_empty)}`);
  }
  check(r.legacy_signature === false,
        '_uv_sync_cmd accepts the extras it must preserve',
        '         the pre-fix signature had no extras parameter at all');
}

console.log('\nsync_existing_venv actually uses the detection');
{
  const be = fs.readFileSync(BE, 'utf8');
  const i = be.indexOf('def sync_existing_venv');
  const body = i === -1 ? '' : be.slice(i, i + 2500);
  check(/detect_installed_extras\(\)/.test(body),
        'the upgrade-in-place path calls detect_installed_extras()',
        '         building the right command is useless if the path users take\n'
        + '           never asks what is installed');
  // Must be the RESULT of the detection, not merely the word "extras", the
  // pre-fix file contains `extra_map` and an `extras` mention in a docstring,
  // and a looser pattern passed against it.
  check(/_uv_sync_cmd\([^)]*extras\s*=\s*keep/.test(body),
        'and passes the detected set into the sync command',
        '         detecting what is installed and then not using it is the same\n'
        + '           as not detecting it');
}

console.log('\nthe failure is visible when it does happen');
{
  const pyw = fs.readFileSync(path.join(ROOT, 'source', 'LingCoT.pyw'), 'utf8');
  const i = pyw.indexOf('Could not load dict_export module');
  check(i !== -1 && /_log\.error\([^)]*dict_export/.test(pyw),
        'a missing pdf tier is LOGGED, not silently returned',
        '         this is the path a stripped venv hits; unlogged, the Export\n'
        + '           button appears to do nothing and the session log is empty');
  check(/install_hint/.test(pyw.slice(Math.max(0, i - 800), i + 800)),
        'and carries an install hint the UI already knows how to render');
}

console.log('\nre-running setup over an existing venv reports a failed check (B-234)');
{
  // main() executed with the sync and the check stubbed; the workspace steps are
  // stubbed too so nothing outside a temp directory is touched.
  const tmp = fs.mkdtempSync(path.join(require('os').tmpdir(), 'lingcot_b234_'));
  const run = checkOk => execFileSync('python3', ['-c', `
import sys, importlib.util as ilu, pathlib
sys.path.insert(0, ${JSON.stringify(path.join(ROOT, 'source'))})
spec = ilu.spec_from_file_location('be', ${JSON.stringify(BE)})
be = ilu.module_from_spec(spec)
try: spec.loader.exec_module(be)
except SystemExit: pass
be.VENV_DIR = pathlib.Path(${JSON.stringify(tmp)})
be._ensure_ws = lambda *a, **k: True
be._migrate_ws = lambda *a, **k: 0
be._migrate_home = lambda *a, **k: 0
be.sync_existing_venv = lambda **k: True
be.check_venv = lambda **k: ${checkOk ? 'True' : 'False'}
sys.argv = ['build_env.py']
print('RC=%s' % be.main())
`], { encoding: 'utf8', env: { ...process.env, LINGCOT_LOG_DIR: tmp } });
  const rc = out => (/RC=(\d+)/.exec(out) || [])[1];
  let bad = null, good = null;
  try { bad = rc(run(false)); good = rc(run(true)); } catch (e) { bad = 'threw: ' + (e.stderr || e.message); }
  check(bad === '1', 'a failed verification after the sync returns 1, so setup.command stops', `got ${bad}`);
  check(good === '0', 'a passing one returns 0', `got ${good}`);
  const log = fs.existsSync(path.join(tmp, 'setup.log')) ? fs.readFileSync(path.join(tmp, 'setup.log'), 'utf8') : '';
  check(/Verification failed after sync/.test(log) && /build_env complete .*existing venv synced/.test(log),
        'and both outcomes are logged', log.slice(-400));
  fs.rmSync(tmp, { recursive: true, force: true });
}

console.log(`\n${pass} passed, ${fail} failed\n`);
process.exit(fail ? 1 : 0);
