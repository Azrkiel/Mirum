"""Local-study preflight; never change registered v1 receipt or historical readers."""
from . import primary, reference, model


class SettingsMismatch(ValueError):
    """Operational refusal, not a measured failure of the selected design."""


def require_effective_case(case):
    """Compare each solver's actual imported globals, not its descriptive SETTINGS dict."""
    expected = {'resultant_n': case['load']['resultant_n'],
                'youngs_modulus_mpa': case['material']['youngs_modulus_mpa'],
                'poisson_ratio': case['material']['poisson_ratio']}
    effective = {}
    for name, adapter in (('primary', primary), ('reference', reference)):
        actual = {'resultant_n': [0, 0, adapter.FORCE], 'youngs_modulus_mpa': adapter.MODULUS,
                  'poisson_ratio': adapter.POISSON}
        for k, val in expected.items():
            if val != actual[k]:
                raise SettingsMismatch(f'{name}.{k}: reviewed {val!r}; effective {actual[k]!r}')
        effective[name] = actual
    limit = case['measurement']['limit_mm']
    if limit != model.LIMIT:
        raise SettingsMismatch(f'decision.limit_mm: reviewed {limit!r}; effective {model.LIMIT!r}')
    effective['decision'] = {'limit_mm': model.LIMIT}
    return effective
