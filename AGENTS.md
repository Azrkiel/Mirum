# Mirum: notes for coding agents

`CLAUDE.md` holds this project's working rules for every coding agent, not only Claude. Read it first.
Its "Testing (every change)" section applies to every change you make here:

- A change that alters behaviour ships its tests in the same pull request.
- A bug fix starts with a regression test that fails on the old code.
- Geometry and numeric code gets a Hypothesis property test beside exact examples.
- Never get CI green by skipping a test, loosening a tolerance or changing an expected value
  without listing it under "Behaviour changes" in the pull request.
- A change is done only when every CI check passes on the pull request's latest commit.

The security rules in `CLAUDE.md` ("Security guardrails") apply as well.
