# H6 bench guidance and applicability register (§8)

Status: **DRAFT, unreviewed.** This register records which published guidance
the H6 bench software and protocol draw on. It is **not** a conformity claim.
No row asserts that Mirum, the bench, a laboratory or an instrument conforms to
any listed document.

Rules for this register:

- *Edition as cited* is the edition the drafter believes current. It was not
  checked against a purchased or licensed copy. A row may be used only after
  the reviewer records the edition actually consulted and the date.
- *Reviewer* and *review date* stay `OPEN` until a named, competent person
  other than the drafter signs. This file contains no signatures.
- *Use* states the narrow purpose. It does not transfer any acceptance
  criterion from the document into the bench decision. The engineering owner
  sets tolerance, coverage and campaign acceptance (§§18–19.1).
- Evidence paths that are not in this repository are under the local evidence
  wave and are not reproduced here.

| # | Document | Edition as cited (unverified) | H6 task / clause | Use in this work | Software or evidence touch point | Applicability limits | Reviewer / date |
|---|---|---|---|---|---|---|---|
| 1 | JCGM 100 *Guide to the expression of uncertainty in measurement* (GUM) | JCGM 100:2008 | §19, §19.1 | First-order propagation including covariance between correlated inputs | `bench_comparison.discrepancy_interval` (gradient·covariance·gradient) | Linear propagation only. No Welch–Satterthwaite or effective degrees of freedom. The caller supplies coverage factor *k* and justifies it in `coverage_statement` | OPEN |
| 2 | JCGM 101 *GUM Supplement 1: Monte Carlo propagation* | JCGM 101:2008 | §19.1 | Not applied. Listed as the alternative if nonlinearity or non-Gaussian inputs make the linear interval inadequate | none | Owner decides whether the linear interval is acceptable | OPEN |
| 3 | JCGM 106 / ISO/IEC Guide 98-4 *Role of measurement uncertainty in conformity assessment* | JCGM 106:2012 | §19 | Vocabulary for treating interval-vs-tolerance results as within, outside or inconclusive | `bench_comparison.disposition` | No guard band or decision rule is adopted from it. The bench output is a screen, `withheld_for_independent_review` | OPEN |
| 4 | JCGM 200 *International vocabulary of metrology* (VIM) | JCGM 200:2012 | §§8, 18.1 | Terminology: calibration, measurement uncertainty, resolution, coverage factor | protocol wording; sensor fields `resolution`, `scale`, `offset` | Terminology only | OPEN |
| 5 | ASME V&V 10 *Verification and validation in computational solid mechanics* | V&V 10-2019 | §§18, 19 | Separates verification (mesh allowance) from validation comparison. Supports freezing predictions before the blind run | mesh allowance reported beside, not pooled into, the interval; held-out split check | Planning guidance only. No validation claim is made | OPEN |
| 6 | ASME V&V 20 *Verification and validation in computational fluid dynamics and heat transfer* | V&V 20-2009 (reaffirmed edition to verify) | §19 | Comparison error E = S − D with combined validation uncertainty, by analogy | `_compare` signed discrepancy, predicted minus observed | Written for CFD and heat transfer. Used here by analogy, so applicability needs reviewer judgement | OPEN |
| 7 | ISO/IEC 17025 *General requirements for the competence of testing and calibration laboratories* | ISO/IEC 17025:2017 | §9, §18.1 | Checks that calibration certificates come from a provider whose accredited scope covers the range used | `sensors.*.certificate` artifact digest; `calibrated_at`/`valid_until` window | Software checks identity and dates only. It cannot check accreditation scope, which the operator must confirm | OPEN |
| 8 | ISO 376 *Calibration of force-proving instruments used for verification of uniaxial testing machines* | ISO 376:2011 | §9 | Possible basis for force transducer calibration | force channel `scale`/`offset`/`raw_range` | Applies only if the actual load cell is calibrated this way. Operator to confirm | OPEN |
| 9 | ISO 7500-1 *Verification and calibration of static uniaxial testing machines — force-measuring system* | ISO 7500-1:2018 | §9 | Possible basis if a testing machine, rather than dead weights, applies the load | force step windows | Not applicable to dead-weight loading. Choose with the actual rig | OPEN |
| 10 | ASTM E4 *Standard practices for force calibration and verification of testing machines* | E4 (year suffix to verify) | §9 | Alternative to row 9 for US-practice laboratories | force step windows | Edition not identified. Do not cite until verified | OPEN |
| 11 | ASME Y14.5 *Dimensioning and tolerancing* | Y14.5-2018 | §9 drawing convention | Drawing convention for article span, datum and tip-sensor geometry | `span_range_mm`, `fixture.lever_mm`, `fixture.tips` | Owner may choose ISO GPS instead (row 12). Record which convention applies | OPEN |
| 12 | ISO 1101 *Geometrical product specifications — geometrical tolerancing* | ISO 1101:2017 | §9 drawing convention | ISO alternative to row 11 | as row 11 | One of rows 11 and 12 applies, not both | OPEN |

## Open items

1. The reviewer verifies each edition against an obtained copy and records the
   copy's source and date.
2. Rows 8–12: the operator selects the rows that match the actual instruments,
   loading method and drawing convention (§9). Strike out the rest; don't delete them.
3. Rows 1, 3, 5, 6: the engineering owner confirms that the interval
   construction and dispositions are acceptable before unblinding (§19.1).
4. No row may be cited as compliance evidence in the integration report.
