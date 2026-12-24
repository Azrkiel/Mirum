"""Throwaway: proves a failing random test turns the nightly run red. Never merge."""
from hypothesis import given, strategies as st


@given(n=st.integers())
def test_deliberately_false(n):
    assert n < 1000
