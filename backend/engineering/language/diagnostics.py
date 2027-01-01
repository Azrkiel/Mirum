"""Reverie diagnostics and source positions (F04).

Positions: ``offset`` is a 0-based byte offset into the UTF-8 source; ``line`` and ``column`` are
1-based, the column counted in Unicode scalar values. Spans are end inclusive, like
``engineering.program.errors.SourceSpan`` (``to_source_span`` converts).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType

# Codes start with MEL-, the language's name when they were frozen: clients, saved records and the frozen
# corpora match on them, so the rename to Reverie (2026-12-24) left them alone. New codes keep the prefix.
# Lexical codes are frozen in LANGUAGE.md (F01); syntax/structure codes are frozen in F04.
LEXICAL = {
    'MEL-L001': 'Invalid UTF-8',
    'MEL-L002': 'Byte-order mark at start of input',
    'MEL-L003': 'NUL byte',
    'MEL-L004': 'Bare CR (not followed by LF)',
    'MEL-L005': 'Disallowed character outside string/comment',
    'MEL-L006': 'Bidirectional control character',
    'MEL-L007': 'Identifier longer than 64 characters',
    'MEL-L008': 'Reserved word used as identifier',
    'MEL-L009': 'Malformed number',
    'MEL-L010': 'Leading zero in number',
    'MEL-L011': 'Number longer than 32 characters',
    'MEL-L012': 'Non-finite number after binary64 conversion',
    'MEL-L013': 'Unterminated string',
    'MEL-L014': 'Newline in string',
    'MEL-L015': 'Raw control character in string',
    'MEL-L016': 'Invalid escape sequence',
    'MEL-L017': 'Malformed \\u escape',
    'MEL-L018': 'Unpaired surrogate escape',
    'MEL-L019': 'String longer than 4096 code points',
    'MEL-L020': 'Block comment not supported',
    'MEL-L021': 'Control character in comment',
    'MEL-L022': 'Source larger than 64 KiB',
    'MEL-L023': 'More than 10,000 tokens',
}
SYNTAX = {
    'MEL-P001': 'Empty source',
    'MEL-P002': 'Missing language header',
    'MEL-P003': 'Unsupported language version',
    'MEL-P004': 'Unexpected token',
    'MEL-P005': 'Missing semicolon',
    'MEL-P006': 'Duplicate assignment',
    'MEL-P007': 'Content after the design block',
    'MEL-P008': 'Nesting deeper than 16',
    'MEL-P009': 'More than 2,000 syntax nodes',
    'MEL-P010': 'List longer than 256 elements',
    'MEL-P011': 'Unexpected end of input',
}

SEMANTIC = {
    'MEL-S001': 'material_source_kind is missing or not "illustrative", "user_supplied" or "documented"',
    'MEL-S002': 'Unknown field for this capability and version',
    'MEL-S003': 'Missing required field (no defaults)',
    'MEL-S004': 'Unknown unit',
    'MEL-S005': 'Unit of the wrong dimension',
    'MEL-S006': 'Physical quantity without a unit',
    'MEL-S007': 'Non-finite value',
    'MEL-S008': 'Wrong kind of value for this field',
    'MEL-S009': 'Text contains a control, format or separator character',
    'MEL-S010': 'Invalid design name',
    'MEL-S011': 'Unsupported capability or capability version',
    'MEL-S012': 'Backend not supported for this capability',
    'MEL-S013': 'Export not supported by this backend and capability',
    'MEL-S014': 'Candidate policy violation',
    'MEL-S015': 'Value rejected by the reviewed brief validation',
    'MEL-S016': 'Invalid source_id label',
    'MEL-S017': 'Reviewed round trip mismatch',
    'MEL-S018': 'Compile deadline exceeded',
    'MEL-S019': 'Invalid program record',
    'MEL-S020': 'Dangling authored reference',
    'MEL-S021': 'Invalid plate dimension',
    'MEL-S022': 'Ambiguous analysis boundary reference',
    'MEL-S023': 'Missing analysis boundary reference',
}
# MEL-S code -> F02 IR code (None: no IR equivalent).
REVERIE_S_IR_CODES = MappingProxyType({
    'MEL-S001': 'IR010', 'MEL-S002': 'IR002', 'MEL-S003': 'IR010', 'MEL-S004': 'IR005',
    'MEL-S005': 'IR006', 'MEL-S006': 'IR006', 'MEL-S007': 'IR007', 'MEL-S008': 'IR010',
    'MEL-S009': 'IR010', 'MEL-S010': 'IR010', 'MEL-S011': 'IR010', 'MEL-S012': 'IR010',
    'MEL-S013': 'IR010', 'MEL-S014': 'IR010', 'MEL-S015': 'IR010', 'MEL-S016': None,
    'MEL-S017': 'IR010', 'MEL-S018': None, 'MEL-S019': 'IR010', 'MEL-S020': 'IR004', 'MEL-S021': 'IR010',
    'MEL-S022': 'IR010', 'MEL-S023': 'IR004',
})

HINTS = {
    'MEL-L001': 'Save the file as UTF-8.',
    'MEL-L002': 'Remove the byte-order mark at the start of the file.',
    'MEL-L003': 'Remove the NUL byte.',
    'MEL-L004': 'Use LF or CRLF line endings.',
    'MEL-L005': 'Outside strings and comments only ASCII letters, digits, _ { } [ ] = ; , and a number sign are allowed.',
    'MEL-L006': 'Remove the bidirectional control character; write it as a \\u escape inside a string if needed.',
    'MEL-L007': 'Use an identifier of at most 64 characters.',
    'MEL-L008': 'language, mirum, design, true, false and null are reserved; choose another name.',
    'MEL-L009': 'Write numbers like 12, -0.5 or 1.5e3.',
    'MEL-L010': 'Remove the leading zero.',
    'MEL-L011': 'Use a number of at most 32 characters.',
    'MEL-L012': 'Use a finite number.',
    'MEL-L013': 'Close the string with a double quote.',
    'MEL-L014': 'Strings are single line; write \\n for a newline.',
    'MEL-L015': 'Escape control characters (for example \\t or \\u0001).',
    'MEL-L016': 'Allowed escapes: \\" \\\\ \\/ \\b \\f \\n \\r \\t \\uXXXX.',
    'MEL-L017': 'Write \\u followed by exactly four hex digits.',
    'MEL-L018': 'Write a surrogate pair as a high \\u escape immediately followed by a low \\u escape.',
    'MEL-L019': 'Use a string of at most 4096 characters.',
    'MEL-L020': 'Use // line comments.',
    'MEL-L021': 'Remove the control character from the comment.',
    'MEL-L022': 'Keep the source at or below 64 KiB.',
    'MEL-L023': 'Keep the source at or below 10,000 tokens.',
    'MEL-P001': 'Start with: language mirum "0.1";',
    'MEL-P002': 'Start with: language mirum "0.1";',
    'MEL-P003': 'Use language mirum "0.1";',
    'MEL-P004': 'Check the syntax: design name { field = value; }',
    'MEL-P005': 'End the statement with ;',
    'MEL-P006': 'Assign each field once.',
    'MEL-P007': 'A file holds exactly one design; remove what follows its closing brace.',
    'MEL-P008': 'Reduce list nesting.',
    'MEL-P009': 'Reduce the number of values.',
    'MEL-P010': 'Use at most 256 elements per list.',
    'MEL-P011': 'Complete the design block and close it with }.',
    'MEL-S001': 'Set material_source_kind to exactly "illustrative", "user_supplied" or "documented".',
    'MEL-S002': 'Remove the field or use one of the fields this capability defines.',
    'MEL-S003': 'Add the missing field; no field has a default.',
    'MEL-S004': 'Use a supported unit such as mm, m, N, kN or MPa.',
    'MEL-S005': 'Use a unit of the dimension this field needs (length, force or pressure).',
    'MEL-S006': 'Write the number with a unit, for example 10 mm.',
    'MEL-S007': 'Use a finite number.',
    'MEL-S008': 'Use the kind of value this field expects: a quantity, a string or a list.',
    'MEL-S009': 'Remove control, invisible format and line separator characters from the text.',
    'MEL-S010': 'Use a design name of lower case letters, digits and _, starting with a letter (at most 64).',
    'MEL-S011': 'Use capability "rectangular_cantilever" with capability_version "1.0.0".',
    'MEL-S012': 'Use backend "occt".',
    'MEL-S013': 'Set exports to exactly ["step", "glb"].',
    'MEL-S014': 'List one to four unique candidate heights inside the capability envelope.',
    'MEL-S015': 'Change the value to one the reviewed brief validation accepts.',
    'MEL-S016': 'Use a relative label of [A-Za-z0-9._-] segments, at most 128 characters, without . or .. segments.',
    'MEL-S017': 'Report this compiler defect; the reviewed round trip did not reproduce the validated brief.',
    'MEL-S018': 'Shorten or simplify the source so it compiles within 2 seconds.',
    'MEL-S019': 'Check the field values; the program record built from them was invalid.',
    'MEL-S020': 'Use an authored datum in the plate program.',
    'MEL-S021': 'Use dimensions that keep all four bores separate and inside the plate.',
    'MEL-S022': 'Select a single named end or support section.',
    'MEL-S023': 'Name the free end for loading and one of the supported clamp sections.',
}

# Reverie 0.2 (LANGUAGE-0.2.md section 10). Construction codes have category semantic, R codes resource,
# X codes execution.
CONSTRUCTION = {
    'MEL-C001': 'Capability items and construction items in one design',
    'MEL-C002': 'Unknown step kind',
    'MEL-C003': 'Unknown field for this step kind',
    'MEL-C004': 'Missing required field (no defaults)',
    'MEL-C005': 'Duplicate field or duplicate name',
    'MEL-C006': 'Undefined name, or a name used above its definition',
    'MEL-C007': 'Reference to the wrong kind of thing',
    'MEL-C008': 'Unknown selector for this step',
    'MEL-C009': 'Wrong kind of value',
    'MEL-C010': 'Wrong dimension',
    'MEL-C011': 'Unknown unit',
    'MEL-C012': 'Value out of range',
    'MEL-C013': 'Invalid choice for a text field',
    'MEL-C014': 'Sketch under-constrained',
    'MEL-C015': 'Sketch over-constrained',
    'MEL-C016': 'Invalid sketch profile',
    'MEL-C017': 'Geometry precondition not met',
    'MEL-C018': 'Invalid requirement',
    'MEL-C019': 'Requirement reads construction',
    'MEL-C020': 'The last step does not produce one solid',
    'MEL-C021': 'Text contains a control, format or separator character',
    'MEL-C022': 'Solid moved twice',  # Reverie 0.3 (R2): a consuming field reads a body that was already moved
    'MEL-C023': 'Dead body',  # Reverie 0.3 (R2): a solid that is neither moved nor the output
    'MEL-C024': 'Operator obligation fails',  # Reverie 0.3 (R1): zero divisor, negative sqrt, non-finite result
    'MEL-C025': 'Component contract does not hold',  # Reverie 0.4 (R3): where, requires or ensures value is false
    'MEL-C026': 'Obligation cannot be decided',  # Reverie 0.3 (R1): refused, never passed
    'MEL-C027': 'Not allowed in a component or a 0.4 name',  # Reverie 0.4 (M3)
    # Reverie 0.4 (U2, LANGUAGE-0.4.md section 13.7)
    'MEL-C028': 'Import not found',  # no store entry for the hash, or its bytes do not hash to it
    'MEL-C029': 'Import names a path, URL or bare name',
    'MEL-C030': 'Import cycle',
    'MEL-C031': 'Not exported by the imported part',  # reading a non-export, or naming an imported step
    'MEL-C032': 'Not a part',  # a part with require, or not one solid; importing a design
    'MEL-C033': 'Selector of the wrong kind',  # Reverie 0.5 (R4): typed faces and edges
    'MEL-C034': 'Placement is not exact or does not hold',  # Reverie 0.5 (U3)
    'MEL-C035': 'Not allowed in an assembly, or an assembly where it cannot go',  # Reverie 0.5 (U3)
    'MEL-C036': 'Not a board, or not allowed there in a board',  # Reverie 0.6
    'MEL-C037': 'Not a name for a part',  # Reverie 0.6
    'MEL-C038': 'A net that cannot be',  # Reverie 0.6
    'MEL-C039': 'A check or a simulation that cannot be judged',  # Reverie 0.6
    'MEL-C040': 'Neither an assembly nor a solid',  # Reverie 0.7
    'MEL-C041': 'A joint that cannot be',  # Reverie 0.7
    'MEL-C042': 'A solid that cannot be',  # Reverie 0.7
    'MEL-C043': 'Not a device, or not allowed there in a device',  # Reverie 0.8
    'MEL-C044': 'A chip that cannot be',  # Reverie 0.9
    'MEL-C045': 'Not how a chip is written',  # Reverie 0.9
    'MEL-C046': 'A name where no line is drawn',  # Reverie 0.11
    'MEL-C047': 'A question without an answer that fits',  # Reverie 0.11
    'MEL-C048': 'A question where none may stand',  # Reverie 0.11
    'MEL-C049': 'No component of that name takes these arguments',  # Reverie 0.11
}
RESOURCE = {
    'MEL-R001': 'More than 2,000 steps',
    'MEL-R002': 'More than 256 pattern instances',
    'MEL-R003': 'Alias chain deeper than 8',
    'MEL-R004': 'Values nested deeper than 32',
    'MEL-R005': 'More than 1,000,000 work units',
    'MEL-R006': 'Compile deadline exceeded',
    'MEL-R007': 'Component calls nested deeper than 8',  # Reverie 0.4 (M3)
    'MEL-R008': 'Expanded name longer than 64 characters',  # Reverie 0.4 (M3)
    'MEL-R009': 'Import graph deeper than 64',  # Reverie 0.4 (U2)
    'MEL-R010': 'More than 10,000,000 units in a model',  # Reverie 0.4 (U2)
    'MEL-R011': 'Too many placements',  # Reverie 0.5 (U3): an array over 1,000,000 or a model over 100,000,000 leaves
    'MEL-R012': 'Worker over its memory cap',  # Reverie 0.5 (U3)
}
EXECUTION = {
    'MEL-X001': 'Step not supported by the backend',
    'MEL-X002': 'Kernel operation failed',
    'MEL-X003': 'Selector no longer matches the body',
    'MEL-X004': 'Result is not exactly one valid solid',
    'MEL-X005': 'Backend unavailable',
    'MEL-X006': 'The circuit engine refused the board',  # Reverie 0.6
    'MEL-X007': 'The STEP file of a solid cannot be used',  # Reverie 0.7
}
HINTS.update({
    'MEL-C001': 'A design either fills in a capability (field = value;) or builds a shape with steps; split it.',
    'MEL-C002': 'Use one of: sketch, extrude, revolve, boolean, fillet, chamfer, shell, pattern, sweep, loft.',
    'MEL-C003': 'Remove the field; each step kind has a fixed field set.',
    'MEL-C004': 'Add the missing field; no field has a default.',
    'MEL-C005': 'Give each field and each name one definition.',
    'MEL-C006': 'Define the name above its first use.',
    'MEL-C007': 'Reference a step that produces the kind of thing this field needs.',
    'MEL-C008': 'Use a selector this step produces, such as start_cap, end_cap, side_1 or side_edges.',
    'MEL-C009': 'Use the kind of value this field expects: a quantity, a string, a list or a reference.',
    'MEL-C010': 'Write the number with a unit of the right dimension, for example 10 mm or 90 deg.',
    'MEL-C011': 'Use a supported unit such as mm, m, in, deg, kg or kg_per_m3.',
    'MEL-C012': 'Use a value inside the allowed range for this field.',
    'MEL-C013': 'Use one of the listed choices, spelled exactly.',
    'MEL-C014': 'Add a constraint for the free coordinate named in the message.',
    'MEL-C015': 'Remove the redundant or conflicting constraint named in the message.',
    'MEL-C016': 'Fix the profile: start first, close last, no zero-length or self-crossing segments.',
    'MEL-C017': 'Fix the setup named in the message (axis, path start, loft planes).',
    'MEL-C018': 'Fix the requirement field named in the message.',
    'MEL-C019': 'Requirements may read let constants only; move the value into a let.',
    'MEL-C020': 'End the design with a step that produces one solid.',
    'MEL-C021': 'Remove control, invisible format and line separator characters from the text.',
    'MEL-C022': 'Use each solid once: add a copy step (copy b { source = a; }) before the first use to use it '
                'twice.',
    'MEL-C023': 'Move the solid into a later step, make it the last step, or delete it.',
    'MEL-C024': 'Change the expression so the divisor is not zero, the sqrt argument is not negative and the '
                'result stays finite.',
    'MEL-C025': 'Change the arguments so the clause named in the message holds, or ask for a contract change.',
    'MEL-C026': 'Rewrite the expression so the quantity named in the message can be decided, for example without '
                'a sqrt that cancels exactly.',
    'MEL-C027': 'A component body holds let, name, steps and use, with parameter types length, angle, mass, '
                'density, temperature, number, count or solid; names may not contain "__".',
    'MEL-C028': 'Put the part in the content store (and mirum.lock) or fix the hash; an entry must hash to its '
                'name.',
    'MEL-C029': 'Import a part by its content hash: use part name = sha256:<64 hex digits>; mirum.lock maps names '
                'to hashes.',
    'MEL-C030': 'Remove one import of the cycle named in the message; imports form a tree or a DAG.',
    'MEL-C031': 'Read only what the part exports; to change one of its steps, edit the part itself.',
    'MEL-C032': 'A part takes no require block and ends with one solid; only parts can be imported.',
    'MEL-C033': 'Select a face or edge of the kind the field takes: planar faces for remove, corner edges for '
                'fillet and chamfer.',
    'MEL-C034': 'Use quarter turns with attach, seat and exports, give attach or move, and seat faces that touch.',
    'MEL-C035': 'An assembly imports, places, exports and checks; parts and designs cannot import assemblies.',
    'MEL-C036': 'A 0.6 file holds one board: stack, outline, limits and hole first, then part, net, source, track, via and area, '
                'simulate, check.',
    'MEL-C037': 'Give it letters and then a number, like R1, U12 or V1.',
    'MEL-C038': 'Put each pin in one net, join at least two pins, and lead a track only to pins of its own net.',
    'MEL-C039': 'Simulate op or transient, call the net that voltages are measured from GND, and measure a current or a '
                'power in a part with two pins.',
    'MEL-C040': 'Write designs and parts in 0.5 and boards in 0.6; a 0.7 file holds one assembly or one solid.',
    'MEL-C041': 'Move each item by one joint, from the smaller to the larger value, and let joints ride on each other in no ring.',
    'MEL-C042': 'A solid holds file = sha256:<64 hex digits>, maker and number if they are known, lets, and points as exports.',
    'MEL-C043': 'A 0.8 file holds one device: use one assembly first, then part, net, wire, simulate, check.',
    'MEL-C044': 'Registers change with name <- value; on the clock, outputs are said with name = value;, and no formula needs itself.',
    'MEL-C046': 'Name a line, an arc, a curve, a circle, a loop or a closing line of a sketch: back: ["line", ...].',
    'MEL-C047': 'Add the answer to the table, or write the value into the design.',
    'MEL-C048': 'Ask in the design, and hand the value to components as an argument.',
    'MEL-C049': 'Use the names and the types of one of those that the message lists.',
    'MEL-C045': 'A chip is process, clock, input, output, register, signal, let, when, test and check, each ending with ; or a block.',
    'MEL-R001': 'Use at most 2,000 steps.',
    'MEL-R002': 'Use at most 256 pattern instances in total.',
    'MEL-R003': 'Point the alias at its target directly; chains are limited to depth 8.',
    'MEL-R004': 'Reduce list nesting to at most 32 levels.',
    'MEL-R005': 'Simplify the design; it exceeds 1,000,000 work units.',
    'MEL-R006': 'Shorten or simplify the source so it compiles within 2 seconds.',
    'MEL-R007': 'Flatten the component calls to at most 8 levels.',
    'MEL-R008': 'Use shorter instance or item names; an expanded name is limited to 64 characters.',
    'MEL-R009': 'Flatten the import graph to at most 64 levels.',
    'MEL-R010': 'Split the model; it may hold at most 10,000,000 units.',
    'MEL-R011': 'Split the array or the model: an array holds at most 1,000,000 elements and a model 100,000,000 '
                'leaf placements.',
    'MEL-R012': 'Split the part: a worker builds within 4 GiB.',
    'MEL-X001': 'Choose a backend that supports this step; there is no fallback.',
    'MEL-X002': 'Change the step values; the kernel could not build them.',
    'MEL-X003': 'Select a face or edge that still exists at this point of the design.',
    'MEL-X004': 'Make the design produce one connected solid.',
    'MEL-X005': 'Retry when the backend is available.',
    'MEL-X006': 'Change what the message names; the engine could not make the board with it.',
    'MEL-X007': 'Use a STEP file that holds at least one closed solid body.',
})

_SNIPPET = 64


def snippet(text: str) -> str:
    """At most 64 characters of user source, non-printables escaped (never echo raw control text)."""
    short = text[:_SNIPPET]
    out = []
    for ch in short:
        code = ord(ch)
        if 0x20 <= code < 0x7f:
            out.append(ch)
        else:
            out.append(f'\\u{code:04x}' if code <= 0xffff else f'\\U{code:08x}')
    return ''.join(out) + ('...' if len(text) > _SNIPPET else '')


@dataclass(frozen=True)
class Position:
    offset: int
    line: int
    column: int


@dataclass(frozen=True)
class Span:
    start: Position
    end: Position  # inclusive

    def to_source_span(self, source_id: str | None = None):
        from engineering.program.errors import SourceSpan
        return SourceSpan(line=self.start.line, column=self.start.column, end_line=self.end.line,
                          end_column=self.end.column, source_id=source_id)


@dataclass(frozen=True)
class Diagnostic:
    code: str
    category: str  # 'lexical' | 'syntax' | 'semantic' | 'resource' | 'execution'
    message: str
    hint: str
    span: Span
    field: str | None = field(default=None)
    ir_code: str | None = None


class ReverieError(ValueError):
    """Raised with exactly one diagnostic (the first error stops compilation, v0.1)."""

    def __init__(self, diagnostic: Diagnostic):
        super().__init__(f'{diagnostic.code} at {diagnostic.span.start.line}:{diagnostic.span.start.column}: '
                         f'{diagnostic.message}')
        self.diagnostic = diagnostic


MelError = ReverieError  # the name before 2026-12-24; the frozen gate scripts (scripts/mel_*.py) import it


def make(code: str, span: Span, message: str | None = None, *, field_name: str | None = None) -> ReverieError:
    if code in LEXICAL:
        category, base = 'lexical', LEXICAL[code]
    elif code in SYNTAX:
        category, base = 'syntax', SYNTAX[code]
    elif code in SEMANTIC:
        category, base = ('resource' if code == 'MEL-S018' else 'semantic'), SEMANTIC[code]
    elif code in CONSTRUCTION:
        category, base = 'semantic', CONSTRUCTION[code]
    elif code in RESOURCE:
        category, base = 'resource', RESOURCE[code]
    elif code in EXECUTION:
        category, base = 'execution', EXECUTION[code]
    else:
        category, base = 'semantic', 'Invalid program'
    hint = HINTS.get(code, 'Fix the value of this field.')
    return ReverieError(Diagnostic(code, category, message or base, hint, span, field_name,
                               REVERIE_S_IR_CODES.get(code)))
