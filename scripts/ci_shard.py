#!/usr/bin/env python3
"""Deterministic test sharding and completeness check for the native CI gate.

Stdlib only. Subcommands:

  collect --out FILE
      Collect the offline gate's node IDs (same pytest args as Dockerfile.verify's
      CMD) and write them, one per line.
  run --shard N --total M --out DIR
      Collect, pick this shard's test FILES, run them, and write
      DIR/shard-N.json with "shard", "exit_code", "ids", "counts", and "skipped".
      "ids" includes skipped tests, and "skipped" records their IDs and reasons.
  check --all FILE REPORT.json...
      Fail unless every shard exited 0 and the union of executed IDs equals the
      collected set exactly (nothing lost, nothing duplicated, nothing extra).
      Print the skipped test IDs and reasons from the shard reports.
  hints REPORT.json...
      Print a HINTS dict (seconds per test file, from "file_seconds" in the shard
      reports) to paste below, so the next runs balance by measured time.

Sharding is by whole file (so module/class fixtures stay together): files are
sorted by weight and greedily placed on the lightest shard (LPT). A file's weight
is its HINTS entry in seconds; a file with no entry is weighted by its collected
test count times the seconds per test of the hinted files (so a new file still
lands sensibly). The result depends only on the collected set and HINTS.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

# Keep in sync with Dockerfile.verify CMD (the gate's pytest invocation).
BASE_ARGS = ["-q", "-p", "no:cacheprovider", "--tb=short",
             "--ignore-glob=backend/tests/test_regen_*.py"]

# Per-file weights in seconds, measured in CI with `ci_shard.py hints` from the shard
# reports. Refresh when shards drift apart; stale or missing entries only cost balance.
# Measured on PR #191's CI run 50367218136 (2026-12-18): 306 files, about 51 minutes of tests.
HINTS: dict = {
    'analysis/tests/test_airfoil.py': 0.1,
    'analysis/tests/test_avl.py': 0.1,
    'analysis/tests/test_lifting_line.py': 0.1,
    'analysis/tests/test_pdf_font_ports.py': 0.1,
    'analysis/tests/test_structure_acceptance.py': 0.1,
    'analysis/tests/test_structure_validation.py': 0.1,
    'analysis/tests/test_structures.py': 0.1,
    'backend/tests/test_acceptance_delivery.py': 8.4,
    'backend/tests/test_access_token_gate.py': 0.1,
    'backend/tests/test_aero_eval_checks.py': 0.1,
    'backend/tests/test_aero_integration.py': 0.1,
    'backend/tests/test_aero_units_frame.py': 14.1,
    'backend/tests/test_assembly_failure_ports.py': 0.1,
    'backend/tests/test_b13_step12_driver.py': 0.1,
    'backend/tests/test_bracket_dimensions.py': 0.3,
    'backend/tests/test_cad_aero.py': 0.1,
    'backend/tests/test_cad_aero_assembly.py': 47.1,
    'backend/tests/test_cad_aero_builders.py': 45.2,
    'backend/tests/test_cad_evaluation_entrypoints.py': 8.4,
    'backend/tests/test_cad_evaluation_stiffness.py': 23.2,
    'backend/tests/test_cad_evaluations.py': 4.2,
    'backend/tests/test_cem_aero.py': 1.6,
    'backend/tests/test_cem_aero_numerics.py': 0.1,
    'backend/tests/test_cem_aero_polar_audit.py': 0.1,
    'backend/tests/test_cem_aero_qualification.py': 0.1,
    'backend/tests/test_cem_aero_section_qualification.py': 0.1,
    'backend/tests/test_cem_aircraft_families.py': 0.5,
    'backend/tests/test_cem_api.py': 0.1,
    'backend/tests/test_cem_attachment.py': 7.0,
    'backend/tests/test_cem_boundary_layer_diagnostic.py': 0.1,
    'backend/tests/test_cem_comparison.py': 18.6,
    'backend/tests/test_cem_compat_e02.py': 0.1,
    'backend/tests/test_cem_coordinate_audit.py': 4.2,
    'backend/tests/test_cem_family_contracts.py': 0.2,
    'backend/tests/test_cem_family_control_response.py': 15.9,
    'backend/tests/test_cem_family_coordinate_polars.py': 0.1,
    'backend/tests/test_cem_family_coupled_aero.py': 2.6,
    'backend/tests/test_cem_family_diagnostics.py': 6.1,
    'backend/tests/test_cem_family_dynamics_control.py': 2.5,
    'backend/tests/test_cem_family_installed.py': 1.0,
    'backend/tests/test_cem_family_native_workflow.py': 36.1,
    'backend/tests/test_cem_family_physics.py': 0.5,
    'backend/tests/test_cem_family_physics_integration.py': 25.1,
    'backend/tests/test_cem_foam_core.py': 8.6,
    'backend/tests/test_cem_foam_transfer.py': 0.1,
    'backend/tests/test_cem_geometry_integrity.py': 0.5,
    'backend/tests/test_cem_mounted_wing.py': 62.0,
    'backend/tests/test_cem_physical.py': 8.3,
    'backend/tests/test_cem_physics_verification.py': 0.1,
    'backend/tests/test_cem_pipeline.py': 19.8,
    'backend/tests/test_cem_requirements.py': 0.1,
    'backend/tests/test_cem_segmented.py': 61.2,
    'backend/tests/test_cem_shapes.py': 3.3,
    'backend/tests/test_cem_structural_adapter.py': 65.1,
    'backend/tests/test_cem_structure.py': 0.3,
    'backend/tests/test_cem_window_coverage.py': 0.1,
    'backend/tests/test_chatgpt_generation.py': 58.9,
    'backend/tests/test_chatgpt_stage4.py': 35.5,
    'backend/tests/test_ci_docs_only.py': 0.1,
    'backend/tests/test_ci_shard.py': 0.1,
    'backend/tests/test_classifier.py': 0.1,
    'backend/tests/test_client_key.py': 0.1,
    'backend/tests/test_compiler_security.py': 0.1,
    'backend/tests/test_config_clamp.py': 0.1,
    'backend/tests/test_critic_loop_verification.py': 0.1,
    'backend/tests/test_dedup_and_persistence.py': 0.1,
    'backend/tests/test_design_closure.py': 0.1,
    'backend/tests/test_domain_d_cad_aero.py': 2.1,
    'backend/tests/test_dragster_api.py': 4.4,
    'backend/tests/test_dragster_cli.py': 1.0,
    'backend/tests/test_dragster_extraction.py': 0.5,
    'backend/tests/test_dragster_geometry.py': 0.3,
    'backend/tests/test_dragster_hardware.py': 15.4,
    'backend/tests/test_dragster_integrated.py': 21.1,
    'backend/tests/test_dragster_intent.py': 0.1,
    'backend/tests/test_dragster_interpret_api.py': 0.2,
    'backend/tests/test_dragster_kernel.py': 9.5,
    'backend/tests/test_dragster_local.py': 3.2,
    'backend/tests/test_dragster_profiles.py': 0.1,
    'backend/tests/test_dragster_spec.py': 0.1,
    'backend/tests/test_dragster_spec_v2.py': 1.0,
    'backend/tests/test_dragster_style_narrow_waist.py': 69.2,
    'backend/tests/test_dragster_style_teardrop.py': 60.1,
    'backend/tests/test_dragster_style_wedge_v2.py': 0.1,
    'backend/tests/test_dragster_ui.py': 1.7,
    'backend/tests/test_dragster_v2_api.py': 58.9,
    'backend/tests/test_dragster_v2_service.py': 23.9,
    'backend/tests/test_dragster_validation_v2.py': 85.4,
    'backend/tests/test_dragster_worker_env.py': 18.1,
    'backend/tests/test_engineering_ai_client_cap.py': 15.8,
    'backend/tests/test_engineering_api.py': 10.3,
    'backend/tests/test_engineering_api_v1.py': 16.0,
    'backend/tests/test_engineering_api_v1_limits.py': 0.3,
    'backend/tests/test_engineering_beam_golden.py': 0.1,
    'backend/tests/test_engineering_briefs.py': 0.4,
    'backend/tests/test_engineering_bundle_limits.py': 13.8,
    'backend/tests/test_engineering_bundles.py': 47.3,
    'backend/tests/test_engineering_cantilever.py': 31.1,
    'backend/tests/test_engineering_capabilities.py': 0.2,
    'backend/tests/test_engineering_contracts.py': 0.4,
    'backend/tests/test_engineering_dragster_adapter.py': 95.3,
    'backend/tests/test_engineering_dragster_proposer.py': 0.1,
    'backend/tests/test_engineering_e05_api.py': 0.5,
    'backend/tests/test_engineering_e05_corpus_dragster.py': 0.1,
    'backend/tests/test_engineering_e05_corpus_glider.py': 0.1,
    'backend/tests/test_engineering_e05_corpus_glider_v2.py': 0.1,
    'backend/tests/test_engineering_e05_corpus_regen.py': 0.1,
    'backend/tests/test_engineering_e05_glider_proposer.py': 0.5,
    'backend/tests/test_engineering_e05_grounding.py': 0.1,
    'backend/tests/test_engineering_e05_live_eval.py': 0.1,
    'backend/tests/test_engineering_e05_live_eval_r2.py': 0.5,
    'backend/tests/test_engineering_e05_refusal_matrix.py': 1.1,
    'backend/tests/test_engineering_e05_regen_clarify.py': 0.1,
    'backend/tests/test_engineering_e05_regen_proposer.py': 0.5,
    'backend/tests/test_engineering_e05_spend.py': 0.1,
    'backend/tests/test_engineering_fea.py': 0.1,
    'backend/tests/test_engineering_g06_calibration.py': 0.1,
    'backend/tests/test_engineering_generator_contracts.py': 0.5,
    'backend/tests/test_engineering_glider_adapter.py': 45.8,
    'backend/tests/test_engineering_glider_closure.py': 0.1,
    'backend/tests/test_engineering_glider_labels.py': 0.1,
    'backend/tests/test_engineering_jobs.py': 16.6,
    'backend/tests/test_engineering_k13_ledger_threads.py': 0.3,
    'backend/tests/test_engineering_k25_route_claim.py': 0.1,
    'backend/tests/test_engineering_k26_conform.py': 0.1,
    'backend/tests/test_engineering_k28_ai_route.py': 0.1,
    'backend/tests/test_engineering_k31_log.py': 0.1,
    'backend/tests/test_engineering_limits.py': 0.1,
    'backend/tests/test_engineering_native.py': 0.3,
    'backend/tests/test_engineering_plate_adapter.py': 5.2,
    'backend/tests/test_engineering_plate_api.py': 0.4,
    'backend/tests/test_engineering_plate_benchmarks.py': 23.1,
    'backend/tests/test_engineering_plate_fea.py': 7.8,
    'backend/tests/test_engineering_plate_native.py': 2.9,
    'backend/tests/test_engineering_plate_qualification.py': 53.0,
    'backend/tests/test_engineering_plate_reference.py': 12.7,
    'backend/tests/test_engineering_plate_spec.py': 0.2,
    'backend/tests/test_engineering_policy.py': 15.2,
    'backend/tests/test_engineering_proposal_contract.py': 0.1,
    'backend/tests/test_engineering_proposer.py': 18.6,
    'backend/tests/test_engineering_proposer_limits.py': 1.9,
    'backend/tests/test_engineering_provider_single_request.py': 2.4,
    'backend/tests/test_engineering_qualification.py': 8.9,
    'backend/tests/test_engineering_quota.py': 0.1,
    'backend/tests/test_engineering_regen_a3.py': 0.1,
    'backend/tests/test_engineering_regen_adapter.py': 11.1,
    'backend/tests/test_engineering_regen_citations.py': 0.1,
    'backend/tests/test_engineering_regen_env.py': 0.1,
    'backend/tests/test_engineering_regen_package_provenance.py': 0.1,
    'backend/tests/test_engineering_regen_provenance.py': 0.1,
    'backend/tests/test_engineering_regen_run_bytes.py': 1.7,
    'backend/tests/test_engineering_router.py': 0.1,
    'backend/tests/test_engineering_search.py': 40.4,
    'backend/tests/test_engineering_service.py': 37.2,
    'backend/tests/test_engineering_spec.py': 0.1,
    'backend/tests/test_engineering_store.py': 0.1,
    'backend/tests/test_execution_lifecycle_ports.py': 0.1,
    'backend/tests/test_export_path_quoting.py': 0.1,
    'backend/tests/test_f09_live_proposal_rehearsal.py': 30.2,
    'backend/tests/test_fastener_representation.py': 3.8,
    'backend/tests/test_gemini_schema_sanitize.py': 0.1,
    'backend/tests/test_gemini_schema_sdk.py': 0.7,
    'backend/tests/test_generate_routing.py': 0.1,
    'backend/tests/test_geometry_ocp_backend.py': 0.1,
    'backend/tests/test_geometry_verification.py': 0.1,
    'backend/tests/test_glider_explorer.py': 3.3,
    'backend/tests/test_glider_flight_conditions.py': 1.7,
    'backend/tests/test_glider_model.py': 3.5,
    'backend/tests/test_glider_search.py': 42.7,
    'backend/tests/test_joint_semantics.py': 148.1,
    'backend/tests/test_language_lexer.py': 0.5,
    'backend/tests/test_language_lower_beam.py': 0.5,
    'backend/tests/test_language_parser.py': 0.2,
    'backend/tests/test_language_semantic.py': 0.5,
    'backend/tests/test_language_semantic_corpus.py': 0.1,
    'backend/tests/test_limiter_key.py': 0.1,
    'backend/tests/test_machinist_subagent.py': 0.3,
    'backend/tests/test_manifest_integrity.py': 0.1,
    'backend/tests/test_md_report.py': 0.1,
    'backend/tests/test_me_readiness.py': 0.1,
    'backend/tests/test_model_registry_wiring.py': 0.1,
    'backend/tests/test_multipart_certificate_ports.py': 16.6,
    'backend/tests/test_native_api_hardening_ports.py': 20.0,
    'backend/tests/test_p0_fixes.py': 0.1,
    'backend/tests/test_pdf_report.py': 0.1,
    'backend/tests/test_phase1_review_fixes.py': 15.1,
    'backend/tests/test_pipeline_cancellation_ports.py': 0.1,
    'backend/tests/test_pmi_containment.py': 0.2,
    'backend/tests/test_process_descendant_ports.py': 2.6,
    'backend/tests/test_process_lifecycle_ports.py': 0.5,
    'backend/tests/test_process_runner_env.py': 0.1,
    'backend/tests/test_program_adapter_native_bay.py': 98.0,
    'backend/tests/test_program_adapter_native_plate.py': 31.1,
    'backend/tests/test_program_adapter_occt_native.py': 31.3,
    'backend/tests/test_program_beam_bridge.py': 0.1,
    'backend/tests/test_program_compiled_beam_native.py': 40.0,
    'backend/tests/test_program_delivered.py': 64.1,
    'backend/tests/test_program_delivered_measure.py': 0.1,
    'backend/tests/test_program_delivered_native.py': 75.1,
    'backend/tests/test_program_editable_plate_native.py': 73.4,
    'backend/tests/test_program_equipment_bay_native.py': 64.0,
    'backend/tests/test_program_evidence_records.py': 0.8,
    'backend/tests/test_program_export_concurrency.py': 0.1,
    'backend/tests/test_program_export_deadlines.py': 0.6,
    'backend/tests/test_program_export_fairness.py': 0.5,
    'backend/tests/test_program_feature_binding.py': 0.2,
    'backend/tests/test_program_hashing.py': 0.1,
    'backend/tests/test_program_interface_api.py': 32.7,
    'backend/tests/test_program_interface_native.py': 30.2,
    'backend/tests/test_program_interface_parity.py': 73.8,
    'backend/tests/test_program_interface_records.py': 0.8,
    'backend/tests/test_program_ir.py': 0.4,
    'backend/tests/test_program_k30.py': 0.7,
    'backend/tests/test_program_k37.py': 0.1,
    'backend/tests/test_program_kernel_mock.py': 0.4,
    'backend/tests/test_program_kernel_negative.py': 0.3,
    'backend/tests/test_program_kernel_occt.py': 0.7,
    'backend/tests/test_program_kernel_picogk.py': 0.6,
    'backend/tests/test_program_kernel_records.py': 0.1,
    'backend/tests/test_program_kernel_registry.py': 0.1,
    'backend/tests/test_program_lock_v0_2.py': 0.1,
    'backend/tests/test_program_n1c1_frozen.py': 0.1,
    'backend/tests/test_program_n1c1_native.py': 0.1,
    'backend/tests/test_program_n1c2_adapter.py': 7.1,
    'backend/tests/test_program_n1c2_idempotency.py': 0.1,
    'backend/tests/test_program_n1c2_routing.py': 0.1,
    'backend/tests/test_program_n1c3_delivered.py': 0.1,
    'backend/tests/test_program_n1c3_hardening.py': 0.2,
    'backend/tests/test_program_n2_frozen.py': 0.1,
    'backend/tests/test_program_n2d2_pin_mix.py': 0.1,
    'backend/tests/test_program_n2e1_records.py': 0.2,
    'backend/tests/test_program_n2e2_bay_result.py': 0.1,
    'backend/tests/test_program_n2e2_common.py': 0.1,
    'backend/tests/test_program_n2e2_delivered_bay.py': 0.2,
    'backend/tests/test_program_n2e2_pin.py': 0.1,
    'backend/tests/test_program_n2e2_routing.py': 0.1,
    'backend/tests/test_program_p02_fixtures.py': 0.4,
    'backend/tests/test_program_picogk_preset.py': 0.1,
    'backend/tests/test_program_planning.py': 0.7,
    'backend/tests/test_program_registry.py': 0.1,
    'backend/tests/test_program_retention.py': 0.1,
    'backend/tests/test_program_revision_diff.py': 0.6,
    'backend/tests/test_program_revision_records.py': 0.6,
    'backend/tests/test_program_revisions.py': 216.1,
    'backend/tests/test_program_revisions_crash.py': 131.6,
    'backend/tests/test_program_revisions_native.py': 86.6,
    'backend/tests/test_program_schemas.py': 0.5,
    'backend/tests/test_program_security_fixes.py': 0.5,
    'backend/tests/test_program_structural_native.py': 46.3,
    'backend/tests/test_program_thermal_native.py': 52.6,
    'backend/tests/test_program_thermal_units.py': 0.1,
    'backend/tests/test_program_units.py': 0.1,
    'backend/tests/test_prompts_schema.py': 0.1,
    'backend/tests/test_propulsion.py': 0.1,
    'backend/tests/test_propulsion_pipeline.py': 0.1,
    'backend/tests/test_propulsion_sampler.py': 0.1,
    'backend/tests/test_propulsion_schema_roundtrip.py': 0.1,
    'backend/tests/test_refine_path_safety.py': 6.4,
    'backend/tests/test_refinement_assembly_reuse_ports.py': 6.5,
    'backend/tests/test_retrieval_hardening_ports.py': 0.1,
    'backend/tests/test_review_regressions.py': 25.9,
    'backend/tests/test_run_release_md.py': 0.1,
    'backend/tests/test_runner_filters.py': 0.1,
    'backend/tests/test_schema_reconcile.py': 0.1,
    'backend/tests/test_solid_set_acceptance.py': 1.1,
    'backend/tests/test_solver_convergence_ports.py': 1.8,
    'backend/tests/test_startup_checks.py': 0.1,
    'backend/tests/test_struct_schemas.py': 0.1,
    'backend/tests/test_struct_stage.py': 0.1,
    'backend/tests/test_struct_stage_validation.py': 0.1,
    'backend/tests/test_structural_acceptance_routes.py': 37.4,
    'backend/tests/test_subagent_contract_ports.py': 0.1,
    'backend/tests/test_subagent_result_contract.py': 0.1,
    'backend/tests/test_subagents_base.py': 0.1,
    'backend/tests/test_te_cusp.py': 3.5,
    'backend/tests/test_text2cad_policy_ports.py': 0.1,
    'backend/tests/test_verdict.py': 0.1,
    'backend/tests/test_verdict_stage.py': 0.1,
    'backend/tests/test_verification_report.py': 0.1,
    'backend/tests/test_vlm_stubs.py': 0.2,
    'backend/tests/test_wing_aero_stage.py': 0.1,
    'backend/tests/test_wing_specs.py': 0.1,
    'frontend/test_acceptance_evidence_ui.py': 0.1,
    'frontend/test_access_gate.py': 0.1,
    'frontend/test_cad_evaluation_ui.py': 0.1,
    'frontend/test_cem_ui.py': 0.7,
    'frontend/test_client_ip.py': 0.1,
    'frontend/test_dragster_state.py': 0.1,
    'frontend/test_dragster_ui.py': 1.6,
    'frontend/test_dragster_v2_ui.py': 1.5,
    'frontend/test_dragster_workspace.py': 0.9,
    'frontend/test_engineering_e05_ui.py': 0.3,
    'frontend/test_engineering_plate_ui.py': 0.1,
    'frontend/test_engineering_state.py': 0.1,
    'frontend/test_engineering_ui_text.py': 0.1,
    'frontend/test_engineering_v1.py': 0.1,
    'frontend/test_glider_ui.py': 1.5,
    'frontend/test_manual_run_state_ports.py': 0.1,
    'frontend/test_program_workspace_artifacts.py': 0.1,
    'frontend/test_program_workspace_m2.py': 0.1,
    'frontend/test_program_workspace_prepared.py': 0.1,
    'frontend/test_refinement_review_regressions.py': 0.1,
    'frontend/test_regen_ui.py': 0.5,
    'frontend/test_streaming_hardening_ports.py': 6.4,
    'frontend/test_vn_diagram.py': 0.1,
    'frontend/test_workspace.py': 0.6,
}

_ID_RE = re.compile(r"^\S+\.py::.+$")


def file_of(node_id):
    return node_id.split("::", 1)[0]


def parse_collect(text):
    return [ln.rstrip("\r") for ln in text.splitlines() if _ID_RE.match(ln.rstrip("\r"))]


def assign(ids, total, hints=None):
    """Return `total` lists of node IDs; each file lands wholly in one shard."""
    hints = HINTS if hints is None else hints
    by_file = {}
    for i in ids:
        by_file.setdefault(file_of(i), []).append(i)
    hinted = [f for f in by_file if f in hints]
    hinted_tests = sum(len(by_file[f]) for f in hinted)
    rate = (sum(float(hints[f]) for f in hinted) / hinted_tests) if hinted_tests else 1.0
    rate = rate if rate > 0 else 1.0
    weights = {f: float(hints[f]) if f in hints else len(v) * rate for f, v in by_file.items()}
    shards = [[] for _ in range(total)]
    loads = [0.0] * total
    for f in sorted(by_file, key=lambda f: (-weights[f], f)):
        n = min(range(total), key=lambda k: (loads[k], k))
        shards[n].extend(sorted(by_file[f]))
        loads[n] += weights[f]
    return shards


def shard_files(ids, shard, total, hints=None):
    return sorted({file_of(i) for i in assign(ids, total, hints)[shard]})


def check(all_ids, runs):
    """Return a list of problems (empty means complete and green)."""
    problems = []
    if not all_ids:
        problems.append("collected set is empty")
    seen = {}
    for n, r in enumerate(runs):
        if r is None:
            problems.append(f"shard {n}: no report (shard did not finish)")
            continue
        if r.get("exit_code") != 0:
            problems.append(f"shard {n}: pytest exit code {r.get('exit_code')}")
        for i in r.get("ids", []):
            seen.setdefault(i, []).append(n)
    want = set(all_ids)
    missing = sorted(want - set(seen))
    extra = sorted(set(seen) - want)
    dups = sorted(i for i, s in seen.items() if len(s) > 1)
    if missing:
        problems.append(f"{len(missing)} collected test(s) missing from shards, e.g. {missing[:5]}")
    if extra:
        problems.append(f"{len(extra)} unexpected test(s) ran, e.g. {extra[:5]}")
    if dups:
        problems.append(f"{len(dups)} duplicate test(s) ran in several shards, e.g. {dups[:5]}")
    return problems


def hints_from(runs):
    """Merge "file_seconds" from shard reports into a HINTS dict (seconds, 1 decimal, at least 0.1)."""
    out = {}
    for r in runs:
        for f, t in ((r or {}).get("file_seconds") or {}).items():
            out[f] = out.get(f, 0.0) + float(t)
    return {f: max(0.1, round(t, 1)) for f, t in sorted(out.items())}


def format_hints(hints):
    lines = ["HINTS: dict = {"]
    lines += [f"    {f!r}: {t}," for f, t in hints.items()]
    lines.append("}")
    return "\n".join(lines)


def _collect():
    p = subprocess.run([sys.executable, "-m", "pytest", *BASE_ARGS, "--collect-only"],
                       capture_output=True, text=True)
    ids = parse_collect(p.stdout)
    if p.returncode != 0 or not ids:
        sys.stderr.write(p.stdout[-4000:] + p.stderr[-4000:])
        raise SystemExit(f"collection failed (exit {p.returncode}, {len(ids)} ids)")
    return ids


class _Recorder:
    def __init__(self) -> None:
        self.outcomes = {}
        self.skipped: dict[str, str] = {}
        self.file_seconds: dict[str, float] = {}

    def pytest_runtest_logreport(self, report) -> None:
        f = file_of(report.nodeid)
        self.file_seconds[f] = self.file_seconds.get(f, 0.0) + float(getattr(report, "duration", 0.0) or 0.0)
        if report.outcome == "skipped":
            longrepr = report.longrepr
            if isinstance(longrepr, tuple) and len(longrepr) == 3 and isinstance(longrepr[2], str):
                reason = longrepr[2].removeprefix("Skipped: ")
            else:
                reason = str(longrepr)[:300]
            self.skipped[report.nodeid] = reason

        if report.when == "setup":
            self.outcomes[report.nodeid] = report.outcome  # setup skips may have no call report
        elif report.when == "call":
            self.outcomes[report.nodeid] = report.outcome
        elif report.outcome == "failed":  # teardown error
            self.outcomes[report.nodeid] = "failed"


def _run(shard, total, out):
    import pytest

    ids = _collect()
    files = shard_files(ids, shard, total)
    mine = {i for i in assign(ids, total)[shard]}
    print(f"[ci_shard] shard {shard}/{total}: {len(files)} files, {len(mine)} of {len(ids)} tests",
          flush=True)
    rec = _Recorder()
    code = int(pytest.main([*BASE_ARGS, *files], plugins=[rec]))
    counts = {}
    for o in rec.outcomes.values():
        counts[o] = counts.get(o, 0) + 1
    skipped = [
        {"id": nodeid, "reason": reason}
        for nodeid, reason in sorted(rec.skipped.items())
    ]
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / f"shard-{shard}.json").write_text(
        json.dumps({"shard": shard, "exit_code": code, "ids": sorted(rec.outcomes),
                    "counts": counts, "skipped": skipped,
                    "file_seconds": {f: round(t, 2) for f, t in sorted(rec.file_seconds.items())}}),
        encoding="utf-8")
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--shard", type=int, required=True)
    r.add_argument("--total", type=int, required=True)
    r.add_argument("--out", required=True)
    k = sub.add_parser("check")
    k.add_argument("--all", required=True)
    k.add_argument("reports", nargs="+")
    h = sub.add_parser("hints")
    h.add_argument("reports", nargs="+")
    a = ap.parse_args(argv)

    if a.cmd == "collect":
        Path(a.out).write_text("\n".join(_collect()) + "\n", encoding="utf-8")
        return 0
    if a.cmd == "run":
        return _run(a.shard, a.total, a.out)
    if a.cmd == "hints":
        print(format_hints(hints_from(json.loads(Path(p).read_text(encoding="utf-8")) for p in a.reports)))
        return 0
    all_ids = [ln for ln in Path(a.all).read_text(encoding="utf-8").splitlines() if ln]
    runs = []
    for p in a.reports:
        runs.append(json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).is_file() else None)
    problems = check(all_ids, runs)
    totals = {}
    skipped = []
    for run in runs:
        if run is None:
            continue
        for o, n in (run.get("counts") or {}).items():
            totals[o] = totals.get(o, 0) + n
        skipped.extend(run.get("skipped", []))
    print(f"collected={len(all_ids)} executed_counts={totals}")
    for skip in sorted(skipped, key=lambda skip: skip["id"]):
        reason = " ".join(skip["reason"].splitlines())
        print(f"SKIPPED {skip['id']} :: {reason}")
    print(f"skipped_total={len(skipped)}")
    for p in problems:
        print(f"FAIL: {p}")
    if not problems:
        print("OK: shards cover the collected set exactly")
    return 1 if problems else 0


if __name__ == "__main__":
    # Running as a script puts scripts/ on sys.path[0]; keep it from shadowing test imports.
    here = str(Path(__file__).resolve().parent)
    sys.path[:] = [p for p in sys.path if str(Path(p or ".").resolve()) != here]
    raise SystemExit(main())
