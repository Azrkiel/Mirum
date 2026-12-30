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
| 5 | ASME V&V 10 *Verification and validation in computational solid mechanics* | V&V 10-2019 | §§18, 19 | Separates verification (mesh allowance) from validation comparison. Supports freezing predictions before the blind run | Mesh allowance kept out of the statistical interval and reported separately. Held-out split check. The screen does widen each displacement decision bound by the allowance before comparing with ±T. Proposed justification under §19.1: the allowance is an empirical bound on numerical error, not a standard uncertainty, so it is added linearly to both ends rather than combined in quadrature. Widening can turn `within` into `inconclusive` or `outside` into `inconclusive`. It can never produce `within`. The reviewer accepts or replaces this justification | Planning guidance only. No validation claim is made | OPEN |
| 6 | ASME V&V 20 *Verification and validation in computational fluid dynamics and heat transfer* | V&V 20-2009 (reaffirmed edition to verify) | §19 | Comparison error E = S − D with combined validation uncertainty, by analogy | `_compare` signed discrepancy, predicted minus observed | Written for CFD and heat transfer. Used here by analogy, so applicability needs reviewer judgement | OPEN |
| 7 | ISO/IEC 17025 *General requirements for the competence of testing and calibration laboratories* | ISO/IEC 17025:2017 | §9, §18.1 | Record the lab's accredited method and range when required | `sensors.*.certificate` artifact digest and `calibrated_at`/`valid_until` window | Operator verifies accreditation scope. Software checks record identity and dates | OPEN |
| 8 | ISO 376 *Calibration of force-proving instruments used for verification of uniaxial testing machines* | ISO 376:2011 | §9 | Possible basis for force transducer calibration | force channel `scale`/`offset`/`raw_range` | Applies only if the actual load cell is calibrated this way. Operator to confirm | OPEN |
| 9 | ISO 7500-1 *Verification and calibration of static uniaxial testing machines — force-measuring system* | ISO 7500-1:2018 | §9 | Possible basis if a testing machine, rather than dead weights, applies the load | force step windows | Not applicable to dead-weight loading. Choose with the actual rig | OPEN |
| 10 | ASTM E4 *Standard practices for force calibration and verification of testing machines* | E4 (year suffix to verify) | §9 | Alternative to row 9 for US-practice laboratories | force step windows | Edition not identified. Do not cite until verified | OPEN |
| 11 | ASME Y14.5 *Dimensioning and tolerancing* | Y14.5-2018 | §9 drawing convention | Drawing convention for article span, datum and tip-sensor geometry | `span_range_mm`, `fixture.lever_mm`, `fixture.tips` | Owner may choose ISO GPS instead (row 12). Record which convention applies | OPEN |
| 12 | ISO 1101 *Geometrical product specifications — geometrical tolerancing* | ISO 1101:2017 | §9 drawing convention | ISO alternative to row 11 | as row 11 | One of rows 11 and 12 applies, not both | OPEN |
| 13 | ASME V&V 10.1 *Illustration of the Concepts of Verification and Validation in Computational Solid Mechanics* | Edition to verify | §8, §18 | Worked example for connecting intended use, measured response and prediction | Dated owner plan, fixture, and held-out comparisons | Reviewer checks applicability to the declared bench case | OPEN |
| 14 | ASTM E111 *Young's Modulus, Tangent Modulus, and Chord Modulus* | Edition to verify | §9, §18 | Document modulus source, lot, condition, geometry, temperature and uncertainty | Article record and prediction inputs | Operator selects the method and records the evidence for the actual article | OPEN |
| 15 | ASTM E74 *Calibration and Verification for Force-Measuring Instruments* | Edition to verify | §9 | Possible method for the actual force-measuring instrument | Force certificate, device range and uncertainty file | Operator selects the method for the instrument and loading setup | OPEN |
| 16 | ISO 14253-1 *Decision rules for verifying conformity or nonconformity with specifications* | Edition to verify | §9 | Measured geometrical decision rules if used for article or fixture dimensions | Article inspection file and spans | Select separately from the displacement-error screen | OPEN |
| 17 | NIST Technical Note 1297 *Guidelines for Evaluating and Expressing the Uncertainty of NIST Measurement Results* | 1994 edition as cited | §8, §19 | Measurement equation, input uncertainty, sensitivity, coverage and shared bias | Pretest uncertainty worksheet and covariance budget | Caller justifies coverage and correlations for the actual campaign | OPEN |
| 18 | BIPM *SI Brochure* | Edition to verify | §8, §18.1 | Use coherent units for forces, geometry, sensor readings and modulus | N, mm, rad and degC channel definitions and N/mm² model inputs | Raw instrument units and calibration transforms are separate records | OPEN |

## Open items

1. The reviewer verifies each edition against an obtained copy and records the
   copy's source and date.
2. The operator records applicability for the actual instruments, loading
   method, modulus source and drawing convention (§9). Of the alternative
   rows 8–12 and 13–16, keep the ones that apply and strike out the rest.
   Don't delete them, so the choice keeps an audit trail.
3. Rows 1, 3, 5, 6: the engineering owner confirms that the interval
   construction and dispositions are acceptable before unblinding (§19.1).
4. No row may be cited as compliance evidence in the integration report.

See the [bench protocol and replay commands](bench-protocol.md).
