"""The shared Hypothesis profiles keep CI reproducible and let the nightly run search wider."""
import importlib.util

import pytest

pytest.importorskip('hypothesis')
from hypothesis import settings  # noqa: E402

from tests import hypothesis_profiles as hp  # noqa: E402


def test_ci_is_the_default_and_is_reproducible(monkeypatch):
    monkeypatch.delenv('HYPOTHESIS_PROFILE', raising=False)
    monkeypatch.delenv('MIRUM_HYPOTHESIS_EXAMPLES', raising=False)
    assert hp.profile_name() == 'ci'
    ci = settings.get_profile('ci')
    assert ci.derandomize is True and ci.database is None and ci.deadline is None
    assert hp.examples(25) == 25


def test_nightly_searches_randomly_with_a_bigger_budget(monkeypatch):
    monkeypatch.setenv('HYPOTHESIS_PROFILE', 'nightly')
    monkeypatch.delenv('MIRUM_HYPOTHESIS_EXAMPLES', raising=False)
    nightly = settings.get_profile('nightly')
    assert nightly.derandomize is False and nightly.database is None
    assert hp.examples(25) == 25 * hp.NIGHTLY_SCALE > 25


def test_dev_keeps_the_local_database(monkeypatch):
    assert settings.get_profile('dev').database is not None
    monkeypatch.setenv('HYPOTHESIS_PROFILE', 'dev')
    monkeypatch.delenv('MIRUM_HYPOTHESIS_EXAMPLES', raising=False)
    assert hp.examples(10) == 40


def test_explicit_count_overrides_every_budget(monkeypatch):
    monkeypatch.setenv('MIRUM_HYPOTHESIS_EXAMPLES', '7')
    assert hp.examples(25) == hp.examples(200) == 7


def test_unknown_profile_is_an_error_not_a_silent_default(monkeypatch):
    monkeypatch.setenv('HYPOTHESIS_PROFILE', 'nighlty')
    with pytest.raises(ValueError, match='nighlty'):
        hp.profile_name()


def test_conftest_loaded_the_profile():
    # The gate runs with no HYPOTHESIS_PROFILE, so the active defaults must be the ci profile's.
    if hp.profile_name() == 'ci':
        assert settings.default.derandomize is True and settings.default.database is None


def test_a_second_copy_of_the_module_changes_no_profile():
    """``tests.hypothesis_profiles`` and ``backend.tests.hypothesis_profiles`` are the same file, loaded twice when both names are imported; by then a profile is active."""
    before = {name: settings.get_profile(name) for name in hp.SCALE}
    spec = importlib.util.spec_from_file_location('second_copy_of_hypothesis_profiles', hp.__file__)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    for name, was in before.items():
        now = settings.get_profile(name)
        assert (now.derandomize, now.database is None, now.deadline) == (was.derandomize, was.database is None, was.deadline), name
