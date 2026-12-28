"""Runs the checks of .github/workflows on this computer, for when GitHub is not to run them. See docs/laptop-checks.md.

    uv run --no-project --python 3.12 --with pyyaml==6.0.2 laptop_checks.py --branch mirum/bought-parts

It reads the steps from the workflow files of the branch itself, so it runs what GitHub would run, and says what it left out.
Each job gets a fresh copy of the code and its own Python in the folder ~/mirum-checks. Nothing else on the computer changes.
Jobs that passed for this commit are not run again, and with --failed none that passed for an earlier one. What failed is also
put together in one file, whose name comes last. Python standard library and PyYAML only.
"""
from __future__ import annotations

import argparse
import json
import ntpath
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

REPO = 'Azrkiel/Mirum'
WINDOWS, MAC = os.name == 'nt', sys.platform == 'darwin'
SYSTEM = 'windows-latest' if WINDOWS else 'macos-latest' if MAC else 'ubuntu-latest'
NAMES = {'windows-latest': 'Windows', 'macos-latest': 'macOS', 'ubuntu-latest': 'Linux'}
GROUPS = {'quick': 'the quick checks of the engine', 'app': 'the tests of the app', 'shapes': 'installing Mirum and building every shape',
          'browser': 'the pages in Chrome', 'gate': 'the full CAD gate'}
QUICK_LEFT_OUT = {'changes', 'quick-checks', 'native-image', 'native-shard', 'native-integration-sum'}
LIBRARIES = 'apt-get update -qq && apt-get install -y -qq libgl1 libglu1-mesa libxrender1 nodejs >/dev/null'  # what GitHub's Linux has and python's image lacks
CHROME = (LIBRARIES + ' && curl -fsSL -o /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb'
          ' && apt-get install -y -qq /tmp/chrome.deb >/dev/null && cp -r /parts parts')

# Results of before they said which branch they are of.
OLD_RESULTS = {'dcaca21e5b93': 'mirum/bought-parts', '20d7108225d3': 'mirum/bought-parts'}


class Stop(Exception):
    """Something to put right before the checks can run."""


def ran(*command, cwd=None, env=None) -> str:
    try:
        done = subprocess.run([str(c) for c in command], cwd=cwd, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
    except FileNotFoundError:
        raise Stop(f'{command[0]} is not installed') from None
    if done.returncode:
        raise Stop(f'{" ".join(map(str, command))[:200]} failed: {done.stderr.strip()[-600:]}')
    return done.stdout.strip()


def bash() -> str:
    """Git's own bash on Windows: the one in System32 belongs to WSL and sees another computer."""
    if not WINDOWS:
        return 'bash'
    root = Path(ran('git', '--exec-path')).parents[2]
    for found in (root / 'bin' / 'bash.exe', root / 'usr' / 'bin' / 'bash.exe'):
        if found.is_file():
            return str(found)
    raise Stop('Git for Windows came without its bash. Install it again from https://git-scm.com')


def chrome() -> str | None:
    if found := shutil.which('google-chrome') or shutil.which('google-chrome-stable'):
        return found
    there = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    return str(there) if MAC and there.is_file() else None


def node() -> str | None:
    """GitHub's computers have it. The tests of the app run the scripts of the pages in it."""
    return shutil.which('node')


def docker() -> bool:
    try:
        return subprocess.run(['docker', 'info'], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


# ------------------------------------------------------------------ what a workflow says

def filled(text, known: dict) -> str:
    """``text`` with GitHub's ``${{ ... }}`` filled in. One that is not known here stops the job instead of changing what it checks."""
    def one(match):
        key = ' '.join(match.group(1).split())
        if key not in known:
            raise Stop(f'the workflow uses ${{{{ {key} }}}}, which this script does not know yet')
        return str(known[key])
    return re.sub(r'\$\{\{(.*?)\}\}', one, str(text), flags=re.S)


def selected(jobs: dict, group: str) -> list:
    """The jobs of ci.yml that a pull request runs: not those for branches of special names."""
    return [name for name, job in jobs.items() if group == 'quick' and name not in QUICK_LEFT_OUT and 'if' not in job]


def without_installs(text: str) -> str:
    """For ``--here``: the same commands with the Python that runs this, and nothing installed."""
    text = re.sub(r'\buv run --no-sync python\b', 'python', text)
    keep, skip = [], False
    for line in text.splitlines():
        if not skip and re.match(r'\s*(python3? -m )?pip (install|check)\b|\s*uv (venv|pip)\b', line):
            skip = line.rstrip().endswith('\\')
            continue
        if skip:
            skip = line.rstrip().endswith('\\')
            continue
        keep.append(line)
    return '\n'.join(keep)


def what_failed(log: Path, most: int = 600) -> list:
    """The lines of a log that say what went wrong: pytest's own report where there is one, and always the end."""
    lines = re.sub(r'\x1b\[[0-9;]*m', '', log.read_text(encoding='utf-8', errors='replace')).splitlines() if log.is_file() else ['there is no log']
    keep, on = set(range(max(0, len(lines) - 80), len(lines))), False
    for n, line in enumerate(lines):
        if re.match(r'=+ (FAILURES|ERRORS|short test summary info) =+$', line):
            on = True
        elif re.match(r'=+ .*(passed|failed|error).* in .*=+$|=+ (warnings summary|slowest .*|PASSES) =+$|--- ', line):
            if on or line.startswith('--- '):
                keep.add(n)
            on = False
        if on or re.match(r'\s*FAILED\b|ERROR\b|Failed:|== |Traceback ', line) or re.search(r'\bFAILED\b +\[', line):
            keep.add(n)
    chosen = sorted(keep)
    if len(chosen) > most:  # the first failures say most, and the end says how it stopped
        chosen = chosen[:most - 100] + chosen[-100:]
    out, before = [], -1
    for n in chosen:
        if n != before + 1:
            out.append('[...]')
        out.append(lines[n][:4000])
        before = n
    return out


# ------------------------------------------------------------------ running

class Checks:
    def __init__(self, args):
        self.args, self.home = args, args.folder.expanduser().resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.bash, self.source, self.python = bash(), self.home / 'code.git', sys.executable
        self.has_docker = not args.no_docker and docker()
        self.rows: list = []
        self.failed: list = []  # [(title, log)]
        self.earlier: dict = {}

    def fetch(self) -> None:
        """The branch as GitHub tests it: put together with main."""
        if not (self.source / 'HEAD').is_file():
            print('Fetching the code', flush=True)
            ran('git', 'clone', '--bare', self.args.repository, self.source)
        ran('git', 'fetch', '--force', '--prune', self.args.repository, '+refs/heads/*:refs/heads/*', cwd=self.source)
        self.head = ran('git', 'rev-parse', '--verify', f'{self.args.branch}^{{commit}}', cwd=self.source)
        main = ran('git', 'rev-parse', 'main', cwd=self.source)
        self.tested = self.head
        if subprocess.run(['git', 'merge-base', '--is-ancestor', main, self.head], cwd=self.source).returncode:
            work = self.fresh(self.home / 'joining')
            ran('git', 'clone', '--no-checkout', self.source, work)
            ran('git', 'checkout', '--detach', self.head, cwd=work)
            who = ['-c', 'user.name=checks', '-c', 'user.email=checks@localhost']
            ran('git', *who, 'merge', '--no-edit', '-m', f'{self.head} with main', main, cwd=work)
            self.tested = ran('git', 'rev-parse', 'HEAD', cwd=work)
            ran('git', 'fetch', work, f'+HEAD:refs/checks/{self.tested}', cwd=self.source)
            self.clear(work)
        self.here = self.home / self.tested[:12]
        self.here.mkdir(exist_ok=True)
        self.state = self.here / 'results.json'
        self.done = json.loads(self.state.read_text()) if self.state.is_file() and not self.args.again else {}
        self.earlier = self._earlier() if self.args.failed else {}

    def _earlier(self) -> dict:
        """{a job: (the commit before this one that it was last run for, its result)}. Only commits of the same branch that this one still
        has in it count: what passed for another branch says nothing about this one."""
        states = sorted((p for p in self.home.glob('*/results.json') if p != self.state), key=lambda p: p.stat().st_mtime)
        if not states:
            raise Stop('--failed needs a run before this one, and there is none in this folder. Leave --failed out')
        out: dict = {}
        for p in states:
            for title, found in json.loads(p.read_text(encoding='utf-8')).items():
                if found.get('branch', OLD_RESULTS.get(p.parent.name)) == self.args.branch and self._has(found.get('head', p.parent.name)):
                    out[title] = (p.parent.name, found)
        return out

    def _has(self, commit: str) -> bool:
        return subprocess.run(['git', 'merge-base', '--is-ancestor', commit, self.head], cwd=self.source, capture_output=True).returncode == 0

    @staticmethod
    def clear(folder: Path) -> bool:
        """Deletes a folder. What cannot be deleted, such as a file that a virus scanner holds, stays: that says nothing about the code."""
        def writable(function, path, _):  # git's own files are read-only on Windows
            try:
                os.chmod(path, 0o700)
                function(path)
            except OSError:
                pass
        long = _long(folder)
        if os.path.lexists(long):
            shutil.rmtree(long, onerror=writable)
        return not os.path.lexists(long)

    def fresh(self, folder: Path) -> Path:
        """``folder`` with nothing in it yet, or one beside it when what was there cannot be deleted."""
        for k in range(1, 100):
            one = folder if k == 1 else folder.with_name(f'{folder.name}-{k}')
            if self.clear(one):
                return one
        raise Stop(f'{folder} cannot be deleted. Close what uses it, or delete it yourself')

    def workflow(self, name: str) -> dict:
        import yaml
        return yaml.safe_load(ran('git', 'show', f'{self.tested}:.github/workflows/{name}', cwd=self.source))

    def job(self, title: str, steps: list, *, python: str = '3.11', linux: bool = False, known: dict | None = None, env: dict | None = None,
            minutes: int = 60, crlf: bool = False, before=None, after=None, first: str = '', mount: Path | None = None, keep: str | None = None) -> bool:
        """Runs the steps of one job, in Docker when it is a Linux job and this is not Linux. ``before`` and ``after`` get its folder;
        ``first`` is what the container has to install, and ``mount`` a folder that it sees as /parts."""
        if self.done.get(title, {}).get('passed') is True:
            self.rows.append((title, 'passed before', self.done[title]['seconds']))
            if not keep:
                self.clear(self.here / _folder(title) / 'code')  # what a run that was stopped left there
            return True
        if self.earlier.get(title, ('', {}))[1].get('passed') is True:
            self.rows.append((title, f'passed for {self.earlier[title][0]}, not run again', 0))
            return True
        inside = linux and not (SYSTEM == 'ubuntu-latest' or self.args.no_docker)
        if inside and not self.has_docker:
            self.rows.append((title, 'left out: Docker is not running', 0))
            return False
        folder = self.fresh(self.here / _folder(title))
        code, scripts = folder / 'code', folder / 'steps'
        scripts.mkdir(parents=True)
        wants_code = any('actions/checkout' in str(s.get('uses')) for s in steps)  # GitHub starts the others in an empty folder
        workspace = '/work/code' if inside else str(code).replace('\\', '/')
        known = {'github.workspace': workspace, 'matrix.os': 'ubuntu-latest' if linux else SYSTEM, 'github.sha': self.tested, 'github.run_id': 'laptop',
                 'github.event.pull_request.head.sha || github.sha': self.head,
                 'github.event.pull_request.head.repo.full_name || github.repository': REPO, **(known or {})}
        began = time.monotonic()
        print(f'\n=== {title}{" (in Docker)" if inside else ""}', flush=True)
        try:
            lines = ['set -u', 'failed=0']
            for n, step in enumerate(s for s in steps if 'run' in s):
                extra = {k: filled(v, known) for k, v in (step.get('env') or {}).items()}
                text = filled(step['run'], known)
                if self.args.here:
                    text = without_installs(text)
                if not inside and WINDOWS:
                    extra = {k: v.replace(':', ';') if k == 'PYTHONPATH' else v for k, v in extra.items()}
                    text = text.replace('"$PWD/out:/out"', f'"{workspace}/out:/out"')
                elif not WINDOWS or inside:
                    extra = {k: v.replace(';', ':') if k == 'PYTHONPATH' else v for k, v in extra.items()}
                exports = ''.join(f'export {k}={_quoted(v)}\n' for k, v in extra.items())
                (scripts / f'{n:02}.sh').write_text(exports + text + '\n', encoding='utf-8', newline='\n')
                name = _quoted(str(step.get('name') or step['run'].strip().splitlines()[0])[:90])
                lines += [f'echo; echo "--- "{name}', f'bash --noprofile --norc -eo pipefail "$STEPS/{n:02}.sh" || {{ echo "FAILED: "{name}; {"failed=1" if step.get("go on") else "exit 1"}; }}']
            lines += ['exit $failed']
            (scripts / 'all.sh').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
            shared = {'CI': 'true', 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', **{k: filled(v, known) for k, v in (env or {}).items()}}
            if inside:
                command, where, around = self._in_docker(folder, python, shared, first, mount, wants_code), folder, None
            else:
                command, where, around = self._natively(folder, code, python, shared, crlf, linux, wants_code), code, None
                around = self.around
                if before:
                    before(code)
            passed = self._follow(command, where, around, folder / 'log.txt', minutes)
            if passed and after:
                after(code)
        except Stop as exc:
            print(f'FAILED: {exc}')
            with open(folder / 'log.txt', 'a', encoding='utf-8') as log:
                log.write(f'\nFAILED: {exc}\n')
            passed = False
        except Exception:  # a mistake of this script ends the job and not the run
            print('FAILED: this script made a mistake here')
            with open(folder / 'log.txt', 'a', encoding='utf-8') as log:
                log.write(f'\nFAILED: this script made a mistake\n{traceback.format_exc()}')
            passed = False
        seconds = round(time.monotonic() - began)
        self.done[title] = {'passed': passed, 'seconds': seconds, 'branch': self.args.branch, 'head': self.head}
        self.state.write_text(json.dumps(self.done, indent=1), encoding='utf-8')
        self.rows.append((title, 'passed' if passed else f'FAILED, see {folder / "log.txt"}', seconds))
        if not passed:
            self.failed.append((title, folder / 'log.txt'))
        if passed and not keep:
            self.clear(code)
            self.clear(folder / 'python')
        return passed

    def _in_docker(self, folder: Path, python: str, env: dict, first: str, mount: Path | None, wants_code: bool) -> list:
        script = (('git clone -q /source /work/code && cd /work/code && git -c advice.detachedHead=false checkout -q "$TESTED" && ' if wants_code else
                  'mkdir -p /work/code && cd /work/code && ')
                  + (first + ' && ' if first else '') + 'STEPS=/steps bash /steps/all.sh')
        flags = [x for k, v in {**env, 'TESTED': self.tested, 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'safe.directory',
                                'GIT_CONFIG_VALUE_0': '*', 'RUNNER_OS': 'Linux', 'RUNNER_TEMP': '/tmp'}.items() for x in ('-e', f'{k}={v}')]
        return ['docker', 'run', '--rm', '--init', '--platform', 'linux/amd64', '-v', f'{self.source.as_posix()}:/source:ro',
                '-v', f'{(folder / "steps").as_posix()}:/steps:ro', *(['-v', f'{mount.as_posix()}:/parts:ro', '--shm-size', '1g'] if mount else []),
                *flags, f'python:{python}', 'bash', '-c', script]

    def _natively(self, folder: Path, code: Path, python: str, env: dict, crlf: bool, linux: bool, wants_code: bool) -> list:
        code.mkdir()
        if wants_code:
            ran('git', '-c', f'core.autocrlf={"true" if crlf and WINDOWS else "false"}', 'clone', '-q', '--no-checkout', self.source, code)
            ran('git', 'config', 'core.autocrlf', 'true' if crlf and WINDOWS else 'false', cwd=code)
            ran('git', 'config', 'core.longpaths', 'true', cwd=code)
            ran('git', 'checkout', '-q', '--detach', self.tested, cwd=code)
        around = {**os.environ, **env}
        for name in ('VIRTUAL_ENV', 'PYTHONHOME', 'PYTHONPATH', 'UV_PROJECT_ENVIRONMENT', 'MIRUM_CIRCUIT_ENGINE'):
            if not self.args.here:
                around.pop(name, None)
        if self.args.here:
            where = Path(self.python).parent
        else:
            ran('uv', 'venv', '-q', '--seed', '--python', python, folder / 'python')
            where = folder / 'python' / ('Scripts' if WINDOWS else 'bin')
        helpers = folder / 'helpers'
        helpers.mkdir()
        tools = {'python3': 'exec python "$@"'}
        if MAC:  # its base64 has no -w
            tools['base64'] = 'test "${1:-}" = -w0 && shift; /usr/bin/base64 "$@" | tr -d "\\n"'
        if found := chrome():
            tools['google-chrome'] = f'exec {_quoted(found.replace(chr(92), "/"))} "$@"'
        for name, text in tools.items():
            (helpers / name).write_text(f'#!/usr/bin/env bash\n{text}\n', encoding='utf-8', newline='\n')
            (helpers / name).chmod(0o755)
        temp = folder / 'temp'
        temp.mkdir()
        slash = {k: str(v).replace('\\', '/') for k, v in {
            'STEPS': folder / 'steps', 'RUNNER_TEMP': temp, 'GITHUB_STEP_SUMMARY': temp / 'summary.md', 'GITHUB_OUTPUT': temp / 'output.txt',
            'MIRUM_HOME': folder / 'mirum-home'}.items()}  # its own, so that nobody's sign-in or parts are touched
        tools_dir = {'UV_TOOL_DIR': folder / 'tools', 'UV_TOOL_BIN_DIR': folder / 'tools-bin'}  # and not the Mirum that is installed here
        self.around = {**{k: str(v) for k, v in tools_dir.items()}, **around, **slash, 'RUNNER_OS': NAMES['ubuntu-latest' if linux else SYSTEM],
                       **({'MSYS_NO_PATHCONV': '1'} if self._uses_docker(folder) else {}), 'DOCKER_DEFAULT_PLATFORM': 'linux/amd64', 'UV_PYTHON_PREFERENCE': 'only-managed',
                       'PATH': os.pathsep.join([str(helpers), str(where), around['PATH']])}
        return [self.bash, '--noprofile', '--norc', str(folder / 'steps' / 'all.sh').replace('\\', '/')]

    @staticmethod
    def _uses_docker(folder: Path) -> bool:
        """Its paths belong to the container, so Git's bash on Windows must leave them. In every other job it has to turn the paths
        that it writes as /c/... into C:/... for the programs of Windows, as it does on GitHub."""
        return any(re.search(r'^\s*docker run ', p.read_text(encoding='utf-8'), re.M) for p in (folder / 'steps').glob('[0-9]*.sh'))

    def _follow(self, command: list, where: Path, env, log: Path, minutes: int) -> bool:
        """Shows what the job says and keeps it. A job that takes three times what GitHub gives it is ended."""
        until = time.monotonic() + 3 * 60 * minutes
        with open(log, 'w', encoding='utf-8') as out, subprocess.Popen(
                command, cwd=where, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding='utf-8', errors='replace') as child:
            try:
                for line in child.stdout:
                    out.write(line)
                    if not self.args.quiet or line.startswith(('--- ', 'FAILED')):
                        sys.stdout.write(line)
                        sys.stdout.flush()
                    if time.monotonic() > until:
                        raise Stop(f'it took longer than {3 * minutes} minutes')
            except BaseException:
                child.kill()
                raise
            return child.wait() == 0

    # -------------------------------------------------------------- the groups

    def quick(self) -> None:
        found = self.workflow('ci.yml')
        for name in selected(found['jobs'], 'quick'):
            job = found['jobs'][name]
            windows = str(job['runs-on']).startswith('windows')
            if windows and not WINDOWS:
                self.rows.append((job['name'], 'left out: needs Windows', 0))
                continue
            python = next((s['with']['python-version'] for s in job['steps'] if 'setup-python' in str(s.get('uses'))), '3.11')
            # its first step sets git up for everyone on the computer; here that is done for this copy alone
            steps = [s for s in job['steps'] if 'git config --global' not in str(s.get('run'))]
            self.job(job['name'], steps, python=python, linux=not windows, env=found.get('env'), minutes=job.get('timeout-minutes', 60))

    def app(self) -> None:
        job = self.workflow('terminal.yml')['jobs']['tests']
        if node():
            self.job(f'Tests ({SYSTEM})', job['steps'], python='3.12', crlf=True, minutes=job['timeout-minutes'])
        else:
            self.rows.append((f'Tests ({SYSTEM})', 'left out: Node.js is not installed', 0))
        if SYSTEM != 'ubuntu-latest' and not self.args.no_docker:
            self.job('Tests (ubuntu-latest)', job['steps'], python='3.12', linux=True, first=LIBRARIES, minutes=job['timeout-minutes'])

    @property
    def parts(self) -> Path:
        """What "shapes" built: for this commit, or for the earlier one that it passed for."""
        before = self.home / self.earlier.get(self.shapes_title, ('', {}))[0] / 'parts'
        return before if self.earlier and self.shapes_title not in self.done and before.is_dir() else self.here / 'parts'

    @property
    def shapes_title(self) -> str:
        return f'Install and build every shape ({SYSTEM})'

    def shapes(self) -> None:
        job = self.workflow('terminal.yml')['jobs']['install']

        def keep(code):
            self.clear(self.here / 'parts')
            shutil.copytree(_long(code / 'parts'), _long(self.here / 'parts'), dirs_exist_ok=True)
        self.job(self.shapes_title, job['steps'], python='3.12', env=job['env'], minutes=job['timeout-minutes'], after=keep)

    def browser(self) -> None:
        """GitHub runs it on Linux, and one of its scripts stops programs in a way that Windows does not have. So on Windows it runs in Docker,
        with a Chrome of its own."""
        job = self.workflow('terminal.yml')['jobs']['view']
        if WINDOWS and not self.has_docker:
            self.rows.append((job['name'], 'left out: Docker is not running', 0))
        elif not WINDOWS and not chrome():
            self.rows.append((job['name'], 'left out: Google Chrome is not installed', 0))
        elif not self.parts.is_dir():
            self.rows.append((job['name'], 'left out: it opens what "shapes" builds, so run that first', 0))
        else:
            self.job(job['name'], job['steps'], python='3.12', linux=WINDOWS, first=CHROME, mount=self.parts, minutes=job['timeout-minutes'],
                     before=lambda code: shutil.copytree(_long(self.parts), _long(code / 'parts')), keep='pictures')

    def gate(self) -> None:
        """The image is built once, its four parts run one after the other, and the last step counts that no test was missed."""
        title = 'Native CAD and offline API regression gate'
        if not self.has_docker:
            self.rows.append((title, 'left out: Docker is not running', 0))
            return
        jobs = self.workflow('ci.yml')['jobs']

        def steps(name, words):
            return [s for s in jobs[name]['steps'] if any(w in str(s.get('name')) for w in words)]
        todo = [{'uses': 'actions/checkout@v4'}, *steps('native-image', ('Build the native', 'Collect the full'))]
        [shard] = steps('native-shard', ('Run this shard',))
        for n in jobs['native-shard']['strategy']['matrix']['shard']:
            todo.append({'name': f'Part {n + 1} of the gate', 'run': shard['run'].replace('${{ matrix.shard }}', str(n)), 'env': {'COV': ''}, 'go on': True})
        todo.append({'name': 'Bring the reports together', 'go on': True, 'run': 'mkdir -p reports && cp out/collected.txt out/shard-*.json reports/'})
        todo += steps('native-integration-sum', ('Union of executed',))
        self.job(title, todo, python='3.11', linux=SYSTEM == 'ubuntu-latest', minutes=180)

    def run(self) -> bool:
        self.fetch()
        print(f'Checking {self.args.branch} at {self.head[:12]}{"" if self.tested == self.head else " together with main"}, in {self.here}')
        for name in self.args.only:
            getattr(self, name)()
        said = [f'{self.args.branch} at {self.head[:12]} on {NAMES[SYSTEM]} ({platform.machine()}, {os.cpu_count()} processors)', '',
                *(f'  {title:<72} {what}{f", {seconds // 60} min {seconds % 60} s" if seconds else ""}' for title, what, seconds in self.rows)]
        print(f'\n{"=" * 78}\n' + '\n'.join(said))
        others = [n for s, n in NAMES.items() if s != SYSTEM and s != 'ubuntu-latest']
        print(f'\nNot covered by this computer: the app on {" and ".join(others)}' + ('' if SYSTEM == 'ubuntu-latest' or self.has_docker else ', and everything on Linux')
              + '. GitHub also measures coverage, which decides nothing.')
        good = all(said.startswith('passed') for _, said, _ in self.rows)
        whole = set(self.args.only) == set(GROUPS)
        if self.failed:
            report = self.home / 'what-failed.txt'
            report.write_text('\n'.join([*said, *(line for title, log in self.failed for line in ('', '#' * 78, title, '', *what_failed(log)))]) + '\n', encoding='utf-8')
            print(f'\nWhat failed, in one file to send: {report}')
        print('\nEverything that ran passed.' if good and whole else '\nEverything passed, but only a part of the checks was asked for.' if good else
              '\nNot everything passed or ran. The lines above say what.')
        return good


def _folder(title: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:40]


def _long(path: Path) -> str:
    """Windows opens a path of 260 characters or more only in this form, and the packages in uv's cache have such paths."""
    text = str(path)
    if not WINDOWS or text.startswith('\\\\?\\'):
        return text
    text = ntpath.normpath(text)
    return '\\\\?\\UNC' + text[1:] if text.startswith('\\\\') else '\\\\?\\' + text


def _quoted(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='Runs the checks that GitHub would run, on this computer.')
    p.add_argument('--branch', default='main', help='the branch to check')
    p.add_argument('--only', default=','.join(GROUPS), help='some of them, with commas: ' + '; '.join(f'{k} ({v})' for k, v in GROUPS.items()))
    p.add_argument('--folder', type=Path, default=Path.home() / 'mirum-checks', help='where the copies, logs and results go')
    p.add_argument('--again', action='store_true', help='also run what passed before for this commit')
    p.add_argument('--failed', action='store_true', help='run only what did not pass the last time, also when that was for an older commit')
    p.add_argument('--quiet', action='store_true', help='show only the steps; the logs have everything')
    p.add_argument('--no-docker', action='store_true', help='run the Linux checks on this system instead, and leave the CAD gate out')
    p.add_argument('--here', action='store_true', help='use the packages of the Python that runs this, and install none')
    p.add_argument('--repository', default=f'https://github.com/{REPO}', help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    args.only = [name.strip() for name in args.only.split(',') if name.strip()]
    if unknown := set(args.only) - set(GROUPS):
        p.error(f'there is no group called {", ".join(sorted(unknown))}')
    try:
        return 0 if Checks(args).run() else 1
    except Stop as exc:
        print(f'Cannot start: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
