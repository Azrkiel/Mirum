import sys
from pathlib import Path
from mirum_terminal import update
f = Path(update.__file__); text = f.read_text(encoding='utf-8')
a = "            except OSError:\n                raise UpdateError('Windows did not let"
assert text.count(a) == 1
text = text.replace(a, "            except OSError:\n                import traceback; traceback.print_exc()\n                raise UpdateError('Windows did not let")
text = text.replace("ARCHIVE = f'https://github.com/{REPO}/archive/refs/heads/main.zip'", f'ARCHIVE = {sys.argv[1]!r}')
f.unlink(); f.write_text(text, encoding='utf-8')
b = f.with_name('build-id.txt'); b.unlink(); b.write_text('e042ef573ebba47bdf21e674485bb5d5417d037d 2026-12-24')
