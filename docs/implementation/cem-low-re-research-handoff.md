# Handoff: low-Re section policy and open research

## Implemented policy

The owner selected a hard admission floor of Re 30,000 with degraded evidence
for 30,000 ≤ Re < 70,000. The separate minimum for new XFOIL spot checks is
Re 50,000. See the [low-Re method decision](cem-low-re-method-decision.md).

The production glider path applies the station rule at trim glide speed. Its
report includes the band flag, the number of stations below Re 70,000 and, for
the degraded band, a log-normal multiplier on profile drag with a factor of
1.30 at P90. Parent validation checks the band flag in discovery, measured-mass
design and shape comparison evidence. It checks the drag prior in screened
design reports. The CEM provenance version is `mirum-cem-glider-0.2.0`.

The reference glider is admitted at a minimum station Re of approximately
30,948 with seven stations below Re 70,000. In the seeded regression fixture,
including the degraded-band prior moves P10 distance from 102.17 m to 97.72 m
and P10 duration from 22.61 s to 21.41 s.

## Open research questions

Literature already used: Lissaman (1983, *Annu. Rev. Fluid Mech.*), critical
Re ≈ 70,000; Klose, Spedding & Jacobs (arXiv:2108.04910), XFOIL against DNS and
two wind tunnels at Re 20,000; Sharpe & Hansman (arXiv:2503.16323), NeuralFoil
and its confidence score; AIAA doi:10.2514/1.45921, bubble penalty below about
50,000. The questions below are not settled by that literature.

- **R1, measured accuracy of NeuralFoil from Re 30,000 to 70,000.** Compare
  NeuralFoil (and XFOIL where it converges) against UIUC Low-Speed Airfoil Tests
  polars (Selig et al., *Summary of Low-Speed Airfoil Data*, vols. 1–5) for
  SD7003, E387, S1223 and a thin flat-bottomed or reflexed section at Re 40,000,
  60,000 and 100,000. Report Cl, Cd and Cm error per band. This is decision P4,
  and it should replace the +30% placeholder.
- **R2, penalty shape.** The current single log-normal factor (+30% at P90) is
  a placeholder. Should there be a steeper tier for 30,000–50,000, where the
  literature reports the largest drag rise and hysteresis? Derive it from R1's
  measured error, not by tuning to keep designs admitted.
- **R3, lift and stall, not just drag.** At Re 20,000 XFOIL underpredicts lift
  and its stall jump depends on sweep direction (Klose et al.). The current
  penalty only widens profile drag. Investigate whether CL slope, CLmax and Cm
  also need low-Re uncertainty, especially for tails and canards used for trim.
- **R4, tail and control surfaces.** The floor applies to tail stations as well
  as the wing. Lightly loaded tails tolerate low Re better than wings. Research
  whether a separate, documented rule for tail and control surfaces is
  justified (for example, judged by sensitivity of trim and stability). Do not
  relax the floor without that evidence.
- **R5, turbulence and Ncrit.** Real launch and flight air is more turbulent
  than Ncrit 9 assumes. Find measured or literature guidance on Ncrit for small
  outdoor gliders, because it moves the separation-bubble behaviour that drives
  this whole problem.
- **R6, whether NeuralFoil's confidence score tracks real error.** It is trained
  on XFOIL convergence, not on measured error. Check against R1's data whether a
  confidence ≥ 0.8 actually predicts small error from Re 30,000 to 70,000.
- **R7, flight calibration plan (G7).** Design the cheapest flight test that
  separates profile drag from induced drag for a degraded-band glider, so the
  calibration step can replace the placeholder with measured values.
