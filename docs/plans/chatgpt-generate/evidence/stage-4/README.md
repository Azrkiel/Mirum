# Stage 4 fixture evidence

This branch contains the Stage 4 code from [PR #165](https://github.com/Azrkiel/Mirum/pull/165) and the files produced by the successful Docker browser fixture runs. Start with the [handoff](../../../../../.claude/handoffs/2026-11-30-stage-4.md) and [Stage 4 evidence and commands](../../stage-4.md).

| Run | Evidence | Downloads | Browser captures |
| --- | --- | --- | --- |
| Skip with viewer validation | [JSON](skip/evidence.json) | [STEP](skip/assembly.step) · [GLB](skip/assembly.glb) | [Preview](skip/preview.png) · [Result](skip/result.png) |
| Continue with answers | [JSON](continue/evidence.json) | [STEP](continue/assembly.step) · [GLB](continue/assembly.glb) | [Preview](continue/preview.png) · [Result](continue/result.png) |

The JSON records the selected fixture model, planner and repair counts, artifact hashes, joint checks, and independent STEP measurements. The final Skip run also compared the GLB loaded in the viewer with the browser download. Both runs used a synthetic ChatGPT account. Live account validation awaits account-holder consent.

For a local rerun, use the [fixture instructions](../../../../../e2e/chatgpt_stage4/README.md). The [cloud Docker files](cloud-docker/) preserve the TLS retry recipes and the fallback Compose override that used dependencies prepared in the cloud workspace. The override contains cloud-specific mount paths. The [worker notes](worker-notes/) record the audits, test commands, and attempts that led to the final evidence.
