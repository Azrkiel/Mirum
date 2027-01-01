# Reverie 0.11 specification: named lines, questions, and one name for several components

Status: 2026-12-31, written before the code and kept true to it. Extension: .mir.

Reverie 0.11 takes over what a review of the research language Blood recommends for Mirum, as far as Reverie lacked it.
Section 9 lists every idea of that review, what Reverie had already, and what was left out and why. No code of Blood's is in it.

| Idea | What could go wrong before | Added |
|---|---|---|
| A stale reference is found, not followed | `plate.side_3` names a line by its number. A line added before it makes it another face, and nothing says so | names for lines (section 2), and a check of every edit (section 6) |
| Effects: what a program needs from outside is written in it | A density is a number that somebody copied into the file. Nothing says which material it was, or where the number comes from | `ask` (section 3) |
| Multiple dispatch | Two ways to give a hole need two names | several components with one name (section 4) |
| Linear edits | An edit that is given up halfway, or is finished twice, is the caller's problem | an edit that ends exactly once (section 7) |
| Evidence that explains a changed result | Two builds differ, and somebody reads both files to find out why | a record of each run, and `mirum compare` (section 8) |

`"0.1"` to `"0.10"` files keep their front ends, records and diagnostics byte for byte.

## 1. Version selection

`language mirum "0.11";` selects the 0.11 front end. A 0.11 file is a `design` or a `part`. An assembly stays at 0.5, 0.7 or 0.10 and may place 0.11 parts (**MEL-C040**).
The words are those of 0.10 plus `ask`. Everything of 0.10 holds, its caps included, unless a section below says otherwise. A text without anything new means the same shape in 0.11 as in
0.10, with the same record apart from the version fields and the source hash.

## 2. Names for the lines of a sketch

```
sketch outline { plane = "XY"; offset = 0 mm; profile = [
  ["start", 0 mm, 0 mm],
  front: ["line", "du", 40 mm, "horizontal"],
  ["line", "vertical", "dv", 20 mm],
  back: ["line", "horizontal", "u", 0 mm],
  ["close"]
]; }
extrude plate { profile = outline; distance = 10 mm; }
shell cup { target = plate; remove = plate.side.back; thickness = 1 mm; }
```

- An entry of a profile may have a name: `name: [...]`. The names of one sketch differ (**MEL-C005**).
- `plate.side.back` is the face that the line `back` makes, `plate.start_edge.back` and `plate.end_edge.back` are its edges at the two ends, and `plate.side_edge.back` is the edge where it starts.
  They stand wherever `plate.side_3` and the others may stand, for the same steps (`extrude`, `revolve`, and what `move` and `copy` make of them) and under the same rules.
- A name is only another way to write the number. The record holds the number, so a file with names has the record of the same file with numbers.
- Numbers stay allowed. A name goes on naming its line when others are added or taken away before it. A number does not (section 6).
- An unknown name is **MEL-C008** and says which names there are. A name on `["start", ...]`, on a `["close"]` that draws nothing, or on a list that is no entry of a profile is **MEL-C046**.
- A name is no name of the design: it cannot be read alone, and it may be the same as that of a step.

## 3. Questions: `ask`

```
design bracket {
  ask metal: density = "steel";
  require { mass_max = 0.2 kg; density = metal; }
  ...
}
```

`ask <name>: <type> = "<what>";` says that the design needs a value that it does not hold. The types are the value types of component parameters: `length`, `angle`, `mass`, `density`, `temperature`, `number`
and `count`. After it, `<name>` is a constant like a `let`.

- **Who answers.** Whoever compiles gives a table of answers with the source. The compiler looks in that table and nowhere else: it opens no file and no address, as in every version (LANGUAGE-0.2.md, rule 2). The same source with the same
  answers gives the same record.
- **No answer is an error.** A question that the table does not answer is **MEL-C047** at the question, with the names that come closest. Nothing is assumed in its place. An answer that is no number, has an unknown unit or is of
  the wrong dimension is **MEL-C047** too, and the message names the table.
- **Where a question may stand.** Only in a `design`, and there not in a component. A component says what it needs in its parameters, and a part is the same for everyone who names its hash. So the questions of a design are
  all in one place (**MEL-C048**).
- **In the record.** The certificate lists every question with its type, its text, its answer and the SHA-256 of the table, under `assumptions.answers`. An answer that a requirement reads is part of the hash of
  the fixed requirements, so another density is another set of requirements.
- A patch does not change a question that a requirement reads (MEL-E004), as with a `let`.
- A question costs one work unit.

### 3.1 Tables of answers

```json
{"schema": "mirum_answers_v0_1", "name": "Workshop, December 2026",
 "answers": {"density": {"steel": "7850 kg_per_m3", "oak": "0.7 g_per_cm3"}, "length": {"clearance for M6": "6.6 mm"}}}
```

- At most 256 KB and 10,000 answers. A name twice in one object, an unknown key and an unknown type are refused.
- An answer is a number with its unit as it would stand in a file. No arithmetic.
- The SHA-256 is that of the canonical JSON, so spacing and order do not count.
- In the terminal, `--answers table.json` names a table. Without it, Mirum's own table answers: the densities of `backend/verification/material.py`, from which it works out the weight of a generated part. That module takes
  aluminium for a material that it does not know. `ask` does not: a material that is not in the table is refused. The table is saved beside the part as `answers.json`, and answers for the design in that folder from
  then on, unless another one is given.

## 4. One name for several components

```
component hole(base: solid, across: length, deep: length) { ... }
component hole(base: solid, across: length, share: number) { ... }

use hole a { base = plate; across = 5 mm; deep = 4 mm; }
use hole b { base = a.body; across = 5 mm; share = 0.5; }
```

- Components may share a name when their parameters tell them apart: the names of the parameters differ, or a parameter with the same name has another type. `number` and `count` do not count as different. Two that no call could tell apart are
  **MEL-C005** at the second.
- A `use` takes the one whose parameters have exactly the names given and types that fit the arguments. At most one fits, by the rule above. It is chosen when the file is compiled, from the text alone.
- When none fits, a component that is alone with its name gives the errors of 0.4 (MEL-C003, C004, C010). Among several it is **MEL-C049**, with each of them listed.
- A component body may use those declared above it, others of its own name included. A call therefore never comes back to itself, as in 0.4.
- The hash of the interface is listed under the name. Where several share it, each is listed under its name with its parameters: `hole(base: solid, across: length, deep: length)`.

## 5. Diagnostics

| Code | Meaning |
|---|---|
| MEL-C046 | A name where no line is drawn |
| MEL-C047 | A question without an answer that fits |
| MEL-C048 | A question where none may stand |
| MEL-C049 | No component of that name takes these arguments |
| MEL-E008 | A patch makes a numbered face or edge another one (section 6) |

## 6. Numbers that would name another line

This holds for patches on files of every version from 0.2, because the numbers have been there since 0.2.

`plate.side_3` is the face of the third line. When an edit adds a line before it, takes one away or puts them in another order, the text still compiles, and the shell opens another side. An edit is therefore compared with what it started from. For
every numbered face or edge that it leaves as written, in a step, in a `name` or in an export, the line that the number stood for is looked up in the new outline:

- An outline with as many entries of the same kinds has the same lines, whatever their numbers and sizes. Entries that changed places have moved.
- Otherwise the entries that are equal from the front, and those equal from the back, are the same lines. What lies between cannot be told apart.
- Where a line has a name in both, the name decides.
- `side_edge_3` is the corner where the third line starts (LANGUAGE-0.2.md section 7), which is where the second one ends. When a line is split, its corner stays with the first half, and its face and the edges along it go with the second.
  This holds for `side_edge.back` too.

When the number stands for another line now, or it cannot be told, the patch is refused with **MEL-E008**. The message says which field it is, and what the line is called now. The patch then sets that field too: to the new
number, or to the old one when the new line is meant. A field that the patch sets is never questioned.

`derive_patch`, which makes a patch out of two files, sets such a field again by itself, so that whoever reviews the patch sees it. `ConstructSession.propose` takes whole files as before, and lists what now names another line
under `stale_references`.

In `mirum edit`, where Mirum knows which line is which, splitting a line or taking one away moves the numbers along. Taking away a line whose face or edge something uses is refused, with the name of what uses it.

What is not compared: numbers inside a component that name a solid from outside, because the component does not know its outline.

## 7. An edit ends exactly once

```python
with session.edit() as edit:      # opens on the accepted revision
    edit.apply(patch)             # as often as needed: nothing is built, the session does not change
    proposal = edit.commit()      # compiles, builds and accepts, or refuses and leaves everything as it was
```

- An edit ends with `commit()` or `rollback()`, once. Anything after that is **EditClosed**, before a file is read or a kernel starts.
- An exception inside the block rolls back. So does leaving the block without either, and that raises **EditForgotten**, because an edit that nobody finished is a mistake.
- `commit()` ends the edit whether the proposal is accepted or not. What was written stays readable as `edit.source`.
- An edit belongs to the revision that it was opened on. When another one was accepted since, `commit()` refuses it with the reason `stale_edit` and builds nothing.

## 8. The record of a run

`mirum build` and everything else in the terminal that makes a part from one Reverie design save `run.json` (`mirum_run_record_v0_1`) beside it. It holds what went in and what came out:

| Part | Contents |
|---|---|
| `source` | design, language version, compiler version, SHA-256 of the source |
| `sizes` | every `let` with a number, and every question with its answer |
| `steps` | each step: its operation, its own numbers, and the SHA-256 of what it makes (LANGUAGE-0.3.md, certificates) |
| `components` | the SHA-256 of each definition, without its name, comments and layout, with those that it uses |
| `limits` | each requirement with its limit and its inputs |
| `answers` | name and SHA-256 of the table, when the design asks |
| `environment` | kernel and adapter version, tolerance policy, Python, platform, build of Mirum |
| `results` | volume, box, the value and verdict of each requirement, SHA-256 of the STEP file |

`mirum compare FIRST SECOND` reads the records of two folders and says, in this order: which results moved further than is accepted, and what differs in what went in. `--accept 0.1%` sets how far a
number may move, as a part of what it was (0.0001 % without it). The command ends with 1 when a result moved further or a verdict changed.

- A step whose own numbers are the same, and that came out different because of a step before it, is not listed: only where a change starts.
- Assemblies have no such record yet.
- When results moved and nothing in the record differs, it says exactly that: the cause is not in the record.

## 9. The ideas of the review, one by one

| Idea | Reverie before 0.11 | Now |
|---|---|---|
| Effects and handlers | nothing: a value from outside was copied in | section 3. No handler that resumes, retries or keeps state: a design is not a running program, and rule 1 rules out loops |
| Stale references | an edit names the hash of the file that it was made for (MEL-E002); nothing for numbers of lines | sections 2 and 6 |
| Regions | each build has a process of its own, and its memory goes with it | left out: Reverie has no memory to manage |
| Linear types | every solid is used exactly once (0.3) | section 7 for edits |
| Affine types | none | left out: nothing in a design may be thrown away unused, and that is on purpose (MEL-C023) |
| Multiple dispatch | none | section 4, at compile time only. There is no runtime to choose in |
| Enums and exhaustive matching | fixed lists of choices, checked (MEL-C013) | left out: with no branches there is nothing to match |
| Generics, traits, closures, macros | components with typed parameters and contracts | left out: a solid is a solid, and rule 1 keeps out functions as values |
| Content addressing | parts by SHA-256 (0.4), hashes of steps and interfaces | section 8 adds the hash of each component definition |
| Foreign functions | the kernels sit behind adapters in processes of their own | left out: a design that calls native code could no longer be checked |
| Golden tests | frozen corpora, an independent rechecker | section 10: every design in the repository, and known failures that report when they are over |
| Self-hosting, proofs | the rechecker derives everything a second time | left out: this says more about Blood than about parts |

## 10. Gates

- At least 10 right and 10 wrong examples for each of names, questions and components of one name. Every wrong one is refused with the code and at the place it was written for. `format(parse(x))` keeps every record, and the rechecker gets every record again.
- Random outlines: a file with names has the record of the file with numbers.
- Random insertions, deletions and exchanges of lines: a number is accepted only where it stands for the same line as before, compared by the solved coordinates.
- Edits: the four cases of the review (the normal way, an exception halfway, a second commit, a rollback after a commit), and random orders of calls against a small model.
- A known volume, an unknown material and a wrong unit for questions. Two runs with one number changed for the comparison.
- `backend/tests/test_reverie_corpus.py` compiles every design in the repository and compares the result with the saved list. A design that fails and is not on the list of known failures fails the test, and so does a known failure that is over.
- Files of 0.1 to 0.10: every record, diagnostic and format byte for byte as before.
