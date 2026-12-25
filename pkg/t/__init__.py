import os, sys, shutil, subprocess, traceback
from pathlib import Path
def attempt(name, f):
    try: print(name, 'ok', f(), flush=True)
    except Exception as e: print(name, 'FAILED', repr(e), getattr(e,'winerror',None), flush=True)
def main():
    exe = Path(os.environ['UV_TOOL_BIN_DIR'])/'t.exe'
    mode = sys.argv[1]
    print('argv0', sys.argv[0], 'base', sys._base_executable, sys.prefix, sys.base_prefix, flush=True)
    if mode == 'naive':
        print(subprocess.run(['uv','tool','install','--python',sys._base_executable,'--reinstall-package','t',sys.argv[2]]).returncode); return
    old = exe.with_name('t.exe.old-1')
    attempt('os.rename', lambda: os.rename(exe, old))
    if not old.exists():
        attempt('replace', lambda: os.replace(exe, old))
        attempt('unlink', lambda: os.unlink(exe))
        attempt('rename to .old.exe', lambda: os.rename(exe, exe.with_name('t-old.exe')))
        attempt('copy', lambda: shutil.copy2(exe, exe.with_name('copy.exe')))
        attempt('to tmp', lambda: os.rename(exe, Path(os.environ['TEMP'])/'t-old.exe'))
        return
    attempt('copy2', lambda: shutil.copy2(old, exe))
    if not exe.exists():
        attempt('copyfile', lambda: shutil.copyfile(old, exe))
        attempt('bytes', lambda: exe.write_bytes(old.read_bytes()))
    attempt('ls', lambda: os.listdir(exe.parent))
    print(subprocess.run(['uv','tool','install','--python',sys._base_executable,'--reinstall-package','t',sys.argv[2]]).returncode)
    attempt('ls', lambda: os.listdir(exe.parent))
