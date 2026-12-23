"""Text prompts through the UI: a beam prompt routes to checked design with a notice; a prompt
no capability claims asks for a ChatGPT sign-in, with no checked label and no provider request.
No ChatGPT connection is configured. The API half lives in test_llm_route_api.py."""
from __future__ import annotations

import pytest
from playwright.sync_api import expect

from harness.ui import CHECKED_WORKFLOW, CheckedFlow, TextToCad, sign_in

BEAM_PROMPT = "Size a rectangular cantilever beam for a tip force with an allowable stress"
PLAIN_PROMPT = "A smooth ergonomic shell for a computer mouse, roughly 120mm long"


def test_beam_prompt_routes_to_checked_design_with_notice(stack, token, page, shot, external_requests):
    sign_in(page, stack.config.ui_url, token)
    home = TextToCad(page)
    home.submit_prompt(BEAM_PROMPT)
    expect(home.route_notice.first).to_be_visible(timeout=240_000)
    expect(home.heading).to_have_text(CHECKED_WORKFLOW, timeout=60_000)
    shot(page, "route_beam")
    assert external_requests == []
    logs = stack.logs(tail=2000)
    assert '"POST /route ' in logs, "UI did not ask the provider-free router"
    assert '"POST /clarify' not in logs and '"POST /plan' not in logs, "UI reached a provider endpoint before routing"


def test_non_capability_prompt_asks_for_a_sign_in_and_makes_no_provider_call(stack, token, page, shot, external_requests):
    sign_in(page, stack.config.ui_url, token)
    home = TextToCad(page)
    home.submit_prompt(PLAIN_PROMPT)
    expect(home.sign_in_alert.first).to_be_visible(timeout=240_000)
    expect(CheckedFlow(page).checked_label).to_have_count(0)
    expect(home.heading).to_have_text("Text to CAD")
    shot(page, "route_plain_sign_in")
    assert external_requests == []
    logs = stack.logs(tail=2000)
    assert '"POST /clarify' not in logs and '"POST /plan' not in logs, "UI asked for a generation without a sign-in"
