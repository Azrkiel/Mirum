"""Reverie scale plan, phase U1: a memoized query engine and the compiler's queries.

``engine.Engine`` reruns a query only when one of its inputs changed, and stops early when a rerun gives the same
output hash. ``compiler.ModelCompiler`` splits a model (a set of Reverie files) into queries over the files, their
steps' content hashes and a Merkle tree, with the same outputs as today's one-shot compile. Off by default: nothing
in the product calls it yet.
"""
