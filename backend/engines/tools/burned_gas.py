"""Makes ``gas_table.json``: energy, gas constant and unburned remains of burned fuel and air, from Cantera's equilibrium with GRI-Mech 3.0's
thermodynamics. Cantera is not needed to run Mirum, only to make this table again: ``python burned_gas.py ../gas_table.json``."""
import json
import sys

import cantera as ct
import numpy as np

# C, H and O per fuel; E85 is 85.7 % ethanol and 14.3 % petrol by mass. LHV in MJ/kg
PETROL = {'C': 1.0, 'H': 1.87, 'O': 0.0, 'lhv': 42.9}
ETHANOL = {'C': 2.0, 'H': 6.0, 'O': 1.0, 'lhv': 26.8}
WEIGH = {'C': 12.011, 'H': 1.008, 'O': 15.999}


def blend(parts):
    atoms = {k: sum(share * fuel[k] / sum(fuel[q] * WEIGH[q] for q in 'CHO') for share, fuel in parts) for k in 'CHO'}  # mol per g
    return {**{k: v / atoms['C'] for k, v in atoms.items()}, 'lhv': sum(share * fuel['lhv'] for share, fuel in parts)}


FUELS = {'petrol': blend([(1, PETROL)]), 'e85': blend([(0.857, ETHANOL), (0.143, PETROL)])}
T = np.arange(300, 3601, 100.0)
PHI, BAR = [0.8, 0.9, 1.0, 1.1, 1.2, 1.3], [20, 120]
gas = ct.Solution('gri30.yaml')
out = {'T': T.tolist(), 'phi': PHI, 'p_bar': BAR, 'fuels': {}}
for name, fuel in FUELS.items():
    need, mass = 1 + fuel['H'] / 4 - fuel['O'] / 2, sum(fuel[q] * WEIGH[q] for q in 'CHO') / 1000  # mol O2 and kg per mol of carbon
    rows = {'afr': round(need * (31.998 + 3.773 * 28.16) / 1000 / mass, 3), 'lhv': round(fuel['lhv'] * 1e6), 'complete': [], 'u': [], 'R': []}
    for phi in PHI:
        n = need / phi
        mix = {'CO2': 1, 'H2O': fuel['H'] / 2, 'O2': max(0, n - need), 'N2': 3.773 * n}
        if n < need:
            short = 2 * (need - n)
            mix.update({'CO2': 1 - short * 0.7, 'CO': short * 0.7, 'H2O': fuel['H'] / 2 - short * 0.3, 'H2': short * 0.3})
        gas.TPX = 1700, 30e5, mix
        gas.equilibrate('TP')
        frozen, carbon = gas.X.copy(), gas['CO'].X[0] + gas['CO2'].X[0]
        left = (gas['CO'].X[0] * 282.98e3 + gas['H2'].X[0] * 241.83e3) / carbon / mass
        rows['complete'].append(round(float(1 - left / rows['lhv']), 4))
        gas.TPX = 298.15, 1e5, frozen
        zero, us, Rs = gas.int_energy_mass, [], []
        for bar in BAR:
            u, R = [], []
            for t in T:
                gas.TPX = t, bar * 1e5, frozen
                if t > 1700:
                    gas.equilibrate('TP')
                u.append(round((gas.int_energy_mass - zero) / 1e3, 2))
                R.append(round(8314.46 / gas.mean_molecular_weight, 2))
            us.append(u)
            Rs.append(R)
        rows['u'].append(us)
        rows['R'].append(Rs)
    out['fuels'][name] = rows
    print(name, rows['afr'], rows['lhv'], rows['complete'])
with open(sys.argv[1], 'w', encoding='utf-8') as handle:
    json.dump(out, handle, separators=(',', ':'))
    handle.write('\n')
