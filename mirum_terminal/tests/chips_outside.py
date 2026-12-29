"""Finished chips before tools that Mirum has nothing to do with. Not part of the test run, because these tools and the process kit are not there.

    python mirum_terminal/tests/chips_outside.py <pdk>/sky130A <folder of a chip> [<another> ...]

KLayout and Magic measure the drawing with the rule files of the process kit. Magic also reads the transistors back out of it, and Netgen compares them with ``<chip>.spice``. Yosys proves
that the gates in ``<chip>.v`` do what ``<chip>-source.v`` says, register by register, with the functions from the factory's own library file. Each tool is looked for on the path."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MAGIC = '''drc off
gds read %(gds)s
load %(top)s
select top cell
drc euclidean on
drc style drc(full)
drc check
drc catchup
puts "MIRUM drc [drc list count total]"
foreach {why boxes} [drc listall why] { puts "MIRUM why $why [lrange $boxes 0 2]" }
extract no all
extract do local
extract all
ext2spice lvs
ext2spice -o %(top)s-drawn.spice
quit -noprompt
'''
MITER = '''read_verilog %(source)s; prep -flatten -top %(top)s; rename %(top)s gold; design -stash g;
read_liberty -ignore_miss_func %(liberty)s; read_verilog %(gates)s; prep -flatten -top %(top)s; rename %(top)s gate; design -stash h;
design -copy-from g -as gold gold; design -copy-from h -as gate gate;
miter -equiv -flatten gold gate both; hierarchy -top both; prep -flatten -top both; async2sync; dffunmap;
sat -verify -tempinduct -prove trigger 0 -seq 1 -set-at 1 in_reset 1 -maxsteps 20 both'''
YOSYS = '''read_verilog %(source)s; prep -flatten -top %(top)s; rename %(top)s gold; design -stash g;
read_liberty -ignore_miss_func %(liberty)s; read_verilog %(gates)s; prep -flatten -top %(top)s; rename %(top)s gate; design -stash h;
design -copy-from g -as gold gold; design -copy-from h -as gate gate;
equiv_make gold gate equiv; prep -flatten -top equiv; opt -full; equiv_struct; equiv_simple; equiv_induct; equiv_status -assert'''


def run(command: list, cwd: Path, **more) -> str:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen', **more}).stdout


def look(pdk: Path, folder: Path) -> dict:
    top = json.loads((folder / 'chip.json').read_text())['chip']
    gds, out = (folder / f'{top}.gds').resolve(), {}
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        if tool := shutil.which('klayout'):
            report = temp / 'faults.xml'
            run([tool, '-b', '-r', str(pdk / 'libs.tech/klayout/drc/sky130A_mr.drc'), '-rd', f'input={gds}', '-rd', f'top_cell={top}', '-rd', f'report={report}', '-rd', 'feol=true', '-rd', 'beol=true',
                 '-rd', 'offgrid=true', '-rd', 'seal=false', '-rd', 'floating_met=false'], temp)
            text = report.read_text() if report.is_file() else ''
            assert '<categories>' in text, 'KLayout did not finish'
            out['klayout'] = sorted(re.findall(r"<item>.*?<category>'?(.*?)'?</category>", text, re.S))
        if tool := shutil.which('magic'):
            (temp / 'go.tcl').write_text(MAGIC % {'gds': gds, 'top': top})
            said = run([tool, '-dnull', '-noconsole', '-rcfile', str(pdk / 'libs.tech/magic/sky130A.magicrc'), 'go.tcl'], temp, PDK_ROOT=str(pdk.parent))
            out['magic'] = [] if re.search(r'^MIRUM drc 0$', said, re.M) else re.findall(r'^MIRUM why (.*)$', said, re.M) or ['Magic did not finish']
            if (tool := shutil.which('netgen')) and (temp / f'{top}-drawn.spice').is_file():
                said = run([tool, '-batch', 'lvs', f'{top}-drawn.spice {top}', f'{(folder / f"{top}.spice").resolve()} {top}', str(pdk / 'libs.tech/netgen/sky130A_setup.tcl'), 'same.out'], temp)
                out['netgen'] = [] if re.search(r'Final result:\s+Circuits match uniquely\.\s+\.', said) or re.search(r'Final result:\s+Circuits match uniquely', said) else [said[-600:]]
        if tool := shutil.which('yosys'):
            liberty = pdk / 'libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib'
            names = {'source': (folder / f'{top}-source.v').resolve(), 'gates': (folder / f'{top}.v').resolve(), 'top': top, 'liberty': liberty}
            said = run([tool, '-p', YOSYS % names], temp)
            if 'Equivalence successfully proven!' not in said and ' reset' in names['source'].read_text():  # register by register it can stop short, so then the outputs, by induction from a reset
                said = run([tool, '-p', MITER % names], temp)
            out['yosys'] = [] if 'Equivalence successfully proven!' in said or 'Induction step proven: SUCCESS!' in said else [said[-600:]]
    return out


def main() -> int:
    pdk, bad = Path(sys.argv[1]).resolve(), 0
    folders = [Path(a) for a in sys.argv[2:]]
    with ThreadPoolExecutor(4) as pool:
        for folder, found in zip(folders, pool.map(lambda f: look(pdk, f), folders)):
            bad += any(found.values())
            print(folder.name, '  '.join(f'{tool} {"ok" if not f else f}' for tool, f in found.items()), flush=True)
    print(f'{len(folders) - bad} of {len(folders)} chips pass')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
