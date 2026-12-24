"""Independent STEP re-read with FreeCAD (Reverie 0.2 gate G3). Run with FreeCAD's own Python:

    <freecad-python> scripts/freecad_reread.py FILE.step [FILE.step ...]

Prints one line per file: FCJSON {"path", "solids", "valid", "volume"}. FreeCAD is not in the gate image;
this script is run where FreeCAD is installed and its output is recorded as evidence.
"""
import sys

import FreeCAD  # noqa: F401  (initialises the FreeCAD application)
import Part
import json


def main(paths):
    for path in paths:
        shape = Part.Shape()
        try:
            shape.read(path)
            solids = shape.Solids
            out = {'path': path, 'solids': len(solids),
                   'valid': bool(shape.isValid()) and all(s.isValid() for s in solids),
                   'volume': shape.Volume}
        except Exception as exc:  # report, never crash the batch
            out = {'path': path, 'solids': 0, 'valid': False, 'error': str(exc)[:200]}
        print('FCJSON ' + json.dumps(out), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
