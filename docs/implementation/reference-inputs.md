# Reference files: drawings, pictures and 3D models as input

A request to `/clarify`, `/requirements`, `/plan` or `/generate` can carry up to two uploaded files, with or
without text. The files are read once, and what they say is used in planning, code writing and the checks.

The terminal app uses the same reader and the same rules on sizes, without the API, and adds video:
[the terminal guide](../terminal.md#add-a-drawing-picture-3d-file-or-video). Video is not accepted here.

## What is accepted

| File | How it is read | What Mirum takes from it |
|---|---|---|
| STEP, IGES | Opened with OpenCASCADE, no model | Exact size, volume, area, body count, every full round hole with diameter, position and direction, plus four rendered views |
| 3MF | Own parser, no model | Exact mesh size in the file's own unit, area, volume when closed, four views |
| STL, OBJ | Own parser, no model | The same, but these formats store no unit: the user picks it, or the sizes stay estimates |
| PDF drawing | Pages drawn with PDFium, text layer read, then one model reading | Sizes with the text they were printed as, form, what is missing |
| DXF drawing | Drawn with ezdxf, dimension text read, then one model reading | The same, and the unit from the DXF header (unless its dimensions are scaled) |
| PNG, JPEG, WebP, BMP | Decoded and encoded again, then one model reading | The same, without a text layer to confirm sizes |

Why these: they are what CAD tools, scanners, phones and slicers export, and each can be read with a library the
backend already ships (PDFium is the one addition). DWG and native CAD files (SLDPRT and others) are closed formats, so the
refusal names the export to use. HEIC, SVG, PLY and GLB are refused the same way.
TIFF is refused too: the pinned Pillow 10.4 has published faults in its TIFF decoder that are fixed only in 13.0, which needs
Python 3.11 and a newer Streamlit. Save a scan as PDF or PNG instead.

The type is decided from the bytes. The file name and content type pick no parser.

## Using it

1. `POST /references` with the raw file as the body. Optional: `?units=mm|cm|m|in|ft` and the header
   `X-Mirum-Filename`. The reply has a `reference_id` and what was measured. No model is called.
2. Send `"references": [{"reference_id": "...", "role": "..."}]` in the generation request.
3. `/plan` returns `references`: every size with its source, conflicts and open questions. Pass the ids of printed sizes
   that the user has compared with the drawing as `confirmed_dimensions` in `/generate`.

`role` has no default because guessing it changes the result:

- `reproduce`: recreate this part. The only role whose sizes can become requirements.
- `modify`: start from this part and change it as the text says.
- `context`: the new part has to work with this one.

In the Streamlit page the uploader sits under the prompt, and a plan made from files is always shown for review.

A request with files stays on the free-form path. The checked workflows (dragster, glider, beam, regen chamber) take typed
sizes only and would drop the file.

## What a size may count as

| Source | Shown as | Becomes a requirement |
|---|---|---|
| The user's own text | stated | Yes, as before. It always beats a file |
| Geometry of a 3D file with a known unit | `measured` | Yes, for `reproduce` |
| Printed on a drawing, and the same number is in the PDF or DXF text | `read`, `confirmed` | Yes, for `reproduce` |
| Printed on a picture, as transcribed by the model | `read` | Only after the user confirms it |
| Estimated by the model, or printed without a known unit, or a claim whose quoted text lacks the number | `inferred` | Never |

Only outside sizes and hole diameters become requirements, because those are what the existing checks can test. The other
sizes guide the planner. These rules are plain code (`reading.settle`, `context.merge`), with a property test
that no other size can become a requirement.

The requirements model never sees the file, so a size from a file cannot come back from it looking like the user's words.

- **Conflicts:** the user's text wins, and the conflict is listed. Two files that disagree set neither size, and
  a question is asked.
- **Missing sizes and units** become questions in `/clarify`.
- **After the build:** for a 3D file to be recreated, the delivered STEP is measured the same way and compared
  (`reference_comparison`). Matching sizes, volume and hole count do not prove the shapes are identical, and it says so.

Files never raise the assurance of a result.

## Safety

- 20 MB per upload, checked while reading. Two files are read at a time and further uploads are refused, not queued. One
  visitor can have one upload in progress and 16 files kept, so nobody can take every slot or push out other people's files.
  An IPv6 /64 counts as one visitor. Without `MIRUM_TRUSTED_CLIENT_HEADER` everyone behind the page counts as one visitor.
- The API itself only looks at the first bytes to decide the type, with checks whose time grows in step with the size.
- Parsing happens in its own process: 45 seconds, 2 GB, no keys in its environment, temporary folder removed afterwards. This is
  a resource limit, not an OS sandbox, the same as for the STEP acceptance worker.
- Limits inside it: 60 megapixels, 6 pages, 7 MB of pictures, 1 million triangles, 200 MB of unpacked 3MF, 10,000 3MF
  placements, 80 MB per written file. Pictures that a DXF names by path are never opened. XML entities are refused, OBJ
  material files are never opened, PDFium builds carry no JavaScript.
- Pictures are rebuilt from pixels, so metadata and the original bytes go no further. The upload itself is not kept. What
  was read stays in memory for up to one hour.
- When it holds an access token, the API hides its own environment from other processes of its user, so a parser bug in a worker cannot read
  the access token through its parent. XFOIL and AVL get no secrets either. Files that the API's
  user can read are still in reach of such a bug, and so is the init process that `compose.release.yml` puts in front of the API.
- A clarifying question can hold words from a file. Answers are therefore sent apart (`answers` in the request), and the
  requirements model sees only the answer, unless the question is one of the fixed size questions worded in `context.py`.
  Questions also carry no number that the user did not give.
- Text in a file is content. It reaches the planner only as bounded, quoted lines labelled as data, and the instructions say not to
  follow it. A model can still be influenced by words in a picture; what limits the damage is that sizes are checked by
  code and generated scripts run in the existing sandbox.
- Parts made from an upload are never used as examples for other requests, also after a refinement (`from_files` in `/refine`,
  which the page sends; other clients have to send it themselves).

Settings (environment): `MIRUM_REFERENCE_MAX_BYTES`, `MIRUM_REFERENCE_TTL_S`, `MIRUM_REFERENCE_MAX_ENTRIES`,
`MIRUM_REFERENCE_MAX_STORE_BYTES`, `MIRUM_REFERENCE_MAX_PER_CLIENT`.

Known limits: requests with files send their pictures with the reading, the plan and every code attempt, so they cost more than
text. They have the same per-minute limits, but like the rest of the free-form path no daily cap. A slow file can hold one of the
two reading slots for 45 seconds, so visitors on two networks together can still delay uploads for others.

## Not proven yet

The tests use fixture models and real CAD. They show that the plumbing, measurements and rules work. Only live runs can show:

- how accurately a ChatGPT model reads real drawings and photos,
- how often the generated part matches a drawing or a 3D file,
- that the ChatGPT subscription service accepts inline pictures on this path (the request follows the public Responses format).

## Next phases

1. Edit a STEP directly instead of rebuilding it from measurements (`modify`).
2. Overlay the result on the 3D file (overlap volume, surface distance), and measure cylinders on meshes.
3. Compare rendered views of the result with a drawing.
4. Files in `/refine`.
