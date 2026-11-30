"""Drive the fixture stack with Chromium and verify downloaded CAD artifacts."""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import expect, sync_playwright

from service import ANSWER, EVIDENCE, MODEL, PROMPT, QUESTION

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harness.guard import guarded_context

COMPOSE = Path(__file__).with_name("compose.yml").resolve()


def compose(*arguments):
    command = ["docker", "compose", "-f", str(COMPOSE)]
    if override := os.environ.get("MIRUM_FIXTURE_COMPOSE_OVERRIDE"):
        command += ["-f", override]
    result = subprocess.run(
        command + ["exec", "-T", *arguments],
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=60,
    )
    return result.stdout


def evidence(service):
    return [json.loads(line) for line in compose(service, "cat", EVIDENCE.as_posix()).splitlines()]


def sign_in(page):
    page.get_by_role("button", name="Sign in with ChatGPT", exact=True).click()
    link = page.get_by_role("link", name="Continue to ChatGPT", exact=True)
    url = link.get_attribute("href")
    assert urlsplit(url).hostname == "auth.openai.com"
    query = parse_qs(urlsplit(url).query)
    # Simulate the consent return in a separate tab while exercising Mirum's actual callback.
    params = urlencode({"state": query["state"][0], "code": "fixture-code", "client_id": "fixture-account"})
    callback = page.context.new_page()
    callback.goto(f"{query['redirect_uri'][0]}?{params}")
    expect(callback.get_by_text("Return to Mirum and select Check sign-in.")).to_be_visible()
    callback.close()
    page.get_by_role("button", name="Check sign-in", exact=True).click()


def browser_flow(directory, clarify):
    external = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
            args=["--enable-unsafe-swiftshader"],
        )
        context = guarded_context(browser, external, viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        page.set_default_timeout(30_000)
        port = os.environ.get("MIRUM_FIXTURE_FRONTEND_PORT", "18501")
        try:
            page.goto(f"http://127.0.0.1:{port}")
            provider = page.get_by_role("radiogroup", name="Generation provider")
            expect(provider.get_by_role("radio", name="ChatGPT", exact=True)).to_be_checked()
            expect(provider.get_by_text("Gemini", exact=True)).to_be_visible()
            sign_in(page)
            page.get_by_role("combobox", name="Model", exact=True).click()
            page.get_by_role("option", name="Fixture alternate model", exact=True).click()
            expect(page.get_by_role("button", name="Describe test part", exact=True)).to_be_enabled()

            prompt = page.get_by_role("textbox", name="prompt", exact=True)
            prompt.fill(PROMPT)
            prompt.press("Tab")
            page.get_by_role("button", name="Generate model", exact=True).click()
            question = page.get_by_role("textbox", name=QUESTION, exact=True)
            expect(question).to_be_visible()
            if clarify == "continue":
                page.get_by_role("combobox", name="Selected Fixture alternate model. Model").click()
                page.get_by_role("option", name="Fixture default model", exact=True).click()
                question.fill(ANSWER)
                page.get_by_role("button", name="Continue with answers", exact=True).click()
            else:
                page.get_by_role("button", name="Skip", exact=True).click()
            approve = page.get_by_role("button", name="Generate assembly", exact=True)
            expect(approve).to_be_visible()
            expect(page.get_by_text("2 part(s) · Assembly", exact=True)).to_be_visible()
            expect(page.get_by_text("Mounting plate with four through holes")).to_be_visible()
            expect(page.get_by_text("10 mm square mounting spacer")).to_be_visible()
            assert [entry["stage"] for entry in evidence("chatgpt")] == [
                "clarification", "requirements", "planning",
            ]
            page.screenshot(path=directory / "preview.png", full_page=True)
            approve.click()
            download_step = page.get_by_role("button", name="Download STEP", exact=True)
            expect(download_step).to_be_visible(timeout=120_000)
            viewer = page.locator('iframe[srcdoc*="renderCanvas"]')
            expect(viewer.content_frame.locator("#renderCanvas")).to_be_visible()
            source = viewer.get_attribute("srcdoc")
            embedded_glb = re.search(r'const b64 = "([A-Za-z0-9+/=]+)";', source)
            assert embedded_glb, "The viewer did not receive GLB bytes"
            frame = next(frame for frame in page.frames if frame.locator("#renderCanvas").count())
            frame.wait_for_function("""
                () => !document.getElementById("babylonjsLoadingDiv") &&
                    window.BABYLON?.EngineStore.Instances.some(engine => engine.scenes.some(scene =>
                        scene.isReady() && scene.meshes.some(mesh =>
                            mesh.name !== "ground" && mesh.getTotalVertices() > 0)))
            """, timeout=30_000)
            page.screenshot(path=directory / "result.png", full_page=True)
            download_step.click()
            with page.expect_download() as step:
                page.get_by_role("button", name="Save STEP", exact=True).click()
            step.value.save_as(directory / "assembly.step")
            with page.expect_download() as glb:
                page.get_by_role("button", name="Download GLB", exact=True).click()
            glb_path = directory / "assembly.glb"
            glb.value.save_as(glb_path)
            assert base64.b64decode(embedded_glb.group(1), validate=True) == glb_path.read_bytes()
        except Exception:
            page.screenshot(path=directory / "failure.png", full_page=True)
            raise
        finally:
            browser.close()
    assert external == [], external


def validate(directory, clarify):
    calls = evidence("chatgpt")
    counts = Counter(call["stage"] for call in calls)
    assert counts == {"clarification": 1, "requirements": 1, "planning": 1,
                      "classification": 2, "machinist": 2, "repair": 1}, counts
    assert {call["model"] for call in calls} == {MODEL}
    assert all(call.get("answer_used", False) == (clarify == "continue")
               for call in calls if call["stage"] in {"requirements", "planning"})
    records = evidence("backend")
    assert any(record.get("gemini_keys_unset") is True for record in records)
    assert not any(record.get("google_call") for record in records)
    preview, = [record["preview"] for record in records if "preview" in record]
    complete, = [record["complete"] for record in records if "complete" in record]
    assert complete["status"] == "done", complete
    assert complete["assurance"] == "unverified_geometry"
    assert complete["downloads"] == {"step": True, "glb": True}
    manifest = complete["manifest"]
    assert preview["assembly_name"] == manifest["assembly_name"]
    for key in ("parts", "mating_rules"):
        preview_items = preview[key]
        assert [{field: item[field] for field in visible} for visible, item in
                zip(preview_items, manifest[key], strict=True)] == preview_items
    certificate = complete["geometry_certificate"]
    assert certificate["passed"] is True
    joints = certificate["assembly_joints"]
    assert joints["passed"] is True and len(joints["joints"]) == 1
    assert joints["joints"][0]["joint"] == "FASTENED"

    hashes = {}
    for extension, signature in (("step", b"ISO-10303-21"), ("glb", b"glTF")):
        data = (directory / f"assembly.{extension}").read_bytes()
        assert data.startswith(signature)
        hashes[extension] = hashlib.sha256(data).hexdigest()
        assert hashes[extension] == certificate["artifacts"][f"{extension}_sha256"]
    assert joints["bindings"]["step_sha256"] == hashes["step"]
    native = json.loads(compose("backend", "python", "/fixture/service.py", "inspect-step", complete["run_id"]))
    assert native["sha256"] == hashes["step"] and native["solid_count"] == 2
    assert [round(length, 5) for length in native["bounds"]] == [80, 50, 10]
    assert native["hole_radii"] == [3.0] * 4
    assert {tuple(round(v, 5) for v in center) for center in native["hole_centers"]} == {
        (-30, -15), (-30, 15), (30, -15), (30, 15),
    }
    summary = {
        "evidence": "fixture, no live account",
        "clarification_path": clarify,
        "run_id": complete["run_id"],
        "model": MODEL,
        "calls": counts,
        "gemini_keys_unset": True,
        "google_calls": 0,
        "joint_checks": joints["joints"],
        "browser_artifact_sha256": hashes,
        "independent_step_measurements": native,
    }
    output = json.dumps(summary, indent=2)
    (directory / "evidence.json").write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--clarification", choices=("skip", "continue"), default="skip")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    browser_flow(args.output, args.clarification)
    validate(args.output, args.clarification)
