"""Render an SVG force–displacement chart from the audited bench report."""

from textwrap import wrap
from xml.etree.ElementTree import Element, SubElement, tostring


def _text(parent, x, y, content, **attributes):
    SubElement(parent, 'text', x=str(x), y=str(y), **attributes).text = content


def _line(parent, x1, y1, x2, y2, color):
    SubElement(parent, 'line', x1=str(x1), y1=str(y1), x2=str(x2), y2=str(y2), stroke=color)


def _axis(values):
    low, high = min(values), max(values)
    if low == high:
        low, high = min(low, 0), max(high, 0)
        if low == high:
            high = 1
    scale = max(abs(low), abs(high))
    start, end = low / scale, high / scale
    ticks = [low * (1 - i / 5) + high * (i / 5) for i in range(6)]

    def fraction(value):
        return (value / scale - start) / (end - start)

    return ticks, fraction


def _panel(root, top, run_id, run, x_axis, y_axis):
    left, right, height = 90, 730, 172
    bottom = top + height
    panel = SubElement(root, 'g')
    _text(panel, left, top - 16, f"{run_id} | article {run['article_id']} | remount {run['remount_id']}",
          **{'font-weight': 'bold'})
    forces, force_fraction = x_axis
    displacements, displacement_fraction = y_axis

    def x(force):
        return round(left + force_fraction(force) * (right - left), 3)

    def y(displacement):
        return round(bottom - displacement_fraction(displacement) * height, 3)

    for force in forces:
        tick = x(force)
        _line(panel, tick, top, tick, bottom, '#e2e8f0')
        _text(panel, tick, bottom + 18, f'{force:.4g}', **{'text-anchor': 'middle'})
    for displacement in displacements:
        tick = y(displacement)
        _line(panel, left, tick, right, tick, '#e2e8f0')
        _text(panel, left - 8, tick + 4, f'{displacement:.4g}', **{'text-anchor': 'end'})
    _line(panel, left, top, left, bottom, '#475569')
    _line(panel, left, bottom, right, bottom, '#475569')
    _text(panel, (left + right) / 2, bottom + 38, 'Measured force (N)', **{'text-anchor': 'middle'})
    center = top + height / 2
    _text(panel, 18, center, 'Displacement (mm)', transform=f'rotate(-90 18 {center})',
          **{'text-anchor': 'middle'})

    for series, key, color in (('measured', 'observed_mm', '#174a7e'),
                               ('predicted', 'predicted_mm', '#9a410d')):
        samples = [(x(row['force_N']), y(row[key]), row) for row in run['trace'] if key in row]
        style = {'stroke-dasharray': '7 4'} if series == 'predicted' else {}
        SubElement(panel, 'polyline', points=' '.join(f'{cx},{cy}' for cx, cy, _ in samples),
                   fill='none', stroke=color, **{'stroke-width': '2', 'data-series': series, **style})
        for cx, cy, row in samples:
            marker = SubElement(panel, 'circle', cx=str(cx), cy=str(cy), r='3',
                                fill='white' if series == 'predicted' else color, stroke=color)
            SubElement(marker, 'title').text = (
                f"{series}, {row['phase']}: {row['force_N']:.8g} N, {row[key]:.8g} mm"
            )


def response_plot(report):
    """Show held-out comparisons at the actual recorded forces, with one panel per remount."""
    runs = [(run_id, run) for run_id, run in sorted(report['runs'].items())
            if run['role'] == 'held_out' and run['status'] == 'compared']
    screen = report['campaign_screen']
    reasons = [line for reason in report.get('campaign_withholding_reasons', []) for line in wrap(reason, 90)]
    legend_y = 70 + 16 * len(reasons)
    height = legend_y + 20 + len(runs) * 272
    root = Element('svg', xmlns='http://www.w3.org/2000/svg', viewBox=f'0 0 760 {height}',
                   width='760', height=str(height),
                   role='img', **{'font-family': 'sans-serif', 'font-size': '12',
                                  'data-plan-sha256': report['plan_sha256'],
                                  'data-capture-index-sha256': report['capture_index_sha256'],
                                  'data-campaign-screen': screen})
    SubElement(root, 'title').text = 'Predicted and measured bench displacement'
    SubElement(root, 'rect', width='100%', height='100%', fill='white')
    _text(root, 24, 26, 'Predicted and measured bench displacement', **{'font-size': '18'})
    _text(root, 24, 48, f'Campaign screen: {screen}', **{'font-weight': 'bold'})
    for index, line in enumerate(reasons):
        _text(root, 24, 66 + index * 16, line)
    if not runs:
        _text(root, 24, legend_y, 'No compared held-out runs. See the audit report for run statuses.')
    else:
        planned = report['held_out']['planned']
        _text(root, 24, legend_y, f'{len(runs)} of {planned} planned held-out runs plotted.')
        _text(root, 275, legend_y, 'Measured, capture order (solid)', fill='#174a7e')
        _text(root, 500, legend_y, 'Predicted at loading steps (dashed)', fill='#9a410d')
        trace = [row for _, run in runs for row in run['trace']]
        x_axis = _axis([row['force_N'] for row in trace])
        y_axis = _axis([row[key] for row in trace for key in ('observed_mm', 'predicted_mm') if key in row])
        for index, (run_id, run) in enumerate(runs):
            _panel(root, legend_y + 37 + index * 272, run_id, run, x_axis, y_axis)
    return tostring(root, encoding='unicode')
