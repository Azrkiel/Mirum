"""Makes a car to try ``mirum car`` with: a W15 and every other number in the middle between its limits. Nobody designed it, and it breaks many limits.

    python plain_car.py <car.json to write>
"""
import json
import sys
from pathlib import Path


def plain() -> dict:
    """The car as ``car.json`` has it, with the numbers of its engine in it."""
    from mirum_terminal import use_backend
    use_backend()
    import numpy as np
    from cars.car import NAMES, decode
    from engines import engine
    from engines.layout import Layout
    layout, brief = Layout(3, 5, gap=60), engine.Brief(power=6e5)
    made = engine.record(engine.decode(np.full((1, len(engine.OPEN[layout.kind])), 0.45), layout, brief, True), 0, layout, True, brief, 0)
    plan = {'engine': 'w15', 'place': 'middle', 'seats': 'stagger', 'drive': 'rear', 'fan': True, 'hybrid': False}
    return json.loads(json.dumps({'plan': plan, 'engine': made, 'numbers': decode(np.full(len(NAMES), 0.5))}, default=float))


if __name__ == '__main__':
    Path(sys.argv[1]).write_text(json.dumps(plain(), indent=1), encoding='utf-8')
