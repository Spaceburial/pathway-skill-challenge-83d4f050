---
name: pathway-skill
description: Create or source-preservingly edit an evidence-bound biological mechanism, signaling, pathway, receptor-cascade, subcellular-localization, or transcription diagram from supplied scientific material. Produces editable SVG, real PDF/PNG, claim evidence, coverage and export checks, and result.json. Not for generic statistics, slides, or decorative images.
---
# Evidence-bound pathway diagram

Process one case. Read the actual scientific files; never infer a pathway from its label or memorized biology. The installed Skill directory is `/skills/weekly-skill`.

## Workflow
1. Read `/input/case.json` and `/input/task.md`, preserving the exact case ID, output-contract keys, filenames, formats and limits. Run:
   `python3 /skills/weekly-skill/run.py prepare --case /input/case.json --task /input/task.md --input-dir /input --work /app/work --out /app/output`
2. Read `/app/work/reading_packet.md`, `source_index.json`, extracted page text, `/app/output/probe.json`, and the original PDFs/images/tables/SVG. Extraction is an index, not a substitute for inspecting source figures or nomenclature.
3. Copy `graph.draft.json` to `/app/work/graph.json` and author it using `schema/graph.schema.json` and native scientific judgement. Decompose the workorder into `requirements`; map every requirement to entity/edge/zone IDs. Complete `source_review` for every source. Preserve literal names, species prefixes, aliases, branches, feedback, modifications, molecular states and direction. Use distinct node instances for distinct locations/states without cloning identity.
4. Use only evidence-supported zones; use extracellular/membrane/cytoplasm/nucleus when those locations are supported. Genes are italic and proteins upright. Set true transmembrane geometry only for supported transmembrane entities. Edges are activate/inhibit/bind/modify/transport; retain modification or transport labels and mark unresolved uncertainty rather than guessing.
5. Every entity and edge needs evidence `{source, page|line|row|field|section|json_pointer, quote, claim}` with a unique source and verbatim quote at that locator. Declare numeric visual channels only from supplied values. Fill `contract_values` for required fields not mapped automatically; never invent a value. Set `_review.scientific=true` only after comparison with originals.
6. For an existing-SVG edit, set `mode=edit`, identify the actual `base_svg`, and describe the complete post-edit graph. Map title/zones/entities/edges to actual SVG and label IDs; add matching semantic data attributes, explicit edge styles and `legend_encoding.svg_ids`. Account for every original/new non-structural ID in `svg_inventory` or an explicit remove operation. Apply `edits` only to existing IDs (or append a uniquely identified element), preserve unrelated content, and never regenerate the source figure. Inline CSS is resolved; unsupported semantic stylesheets must be converted rather than ignored.
7. Keep `_review.visual=false` and run:
   `python3 /skills/weekly-skill/run.py build --case /input/case.json --task /input/task.md --input-dir /input --work /app/work --out /app/output --graph /app/work/graph.json`
8. Inspect `figure.png`, editable `figure.svg`, `verification.json`, evidence/coverage tables and `export_report.json`. Fix scientific, contract, layout or export failures. After inspecting the actual render, set `_review.visual=true` and rebuild. Repeat visual review after every change.

## Validation
- `result.json` mirrors `case_id`, any supplied `case_version`, and every output-contract key at the root; required values are non-empty and correctly typed.
- Every represented requirement maps to existing graph objects. Every entity/edge quote is recovered at its cited locator; every encoded number occurs in its evidence.
- Shapes/fonts distinguish entity classes; terminals/line styles distinguish all five relations. Direction, compartments, transmembrane geometry, branches and feedback match the evidence.
- SVG contains native text, unique IDs and semantic layers. Edit mode retains the original, reconciles every semantic ID and CSS-computed style, and proves preservation of unrelated XML, including ID-less elements.
- PDF/PNG are current-SVG exports; PDF labels and embedded fonts are checked, and PNG dimensions/nonblank pixels are checked. No stale artifact can satisfy a check.
- `parse.status` describes input extraction; `case_status` describes completion. Missing required input=`blocked`, validation/export failure=`incomplete`, unexpected failure=`failed`; `complete` requires zero failed checks.

## Failure modes and budget
| Symptom | Action |
|---|---|
| Missing/ambiguous fact | Exclude unsupported claim or record uncertainty/missing_information; never fabricate |
| Image-only/PDF extraction gap | Inspect original or OCR if available; mark partial extraction and review explicitly |
| Font/renderer missing | Use recorded fallback; missing glyphs or required exports remain incomplete |
| Dense graph/collision | Adjust supported ranks/order/coordinates, rerender and inspect; do not shrink labels into illegibility |
| Contract field unmappable | Supply a defensible typed value or missing_information; do not force it into a path |
| Time nearly exhausted | Keep the valid partial result and current artifacts; do not alter status to conceal failures |

The per-case budget is 900 seconds and 64 model requests. `prepare` writes recoverable checkpoints before scientific authoring. See `README.md` for the IR, dependencies, edit operations, outputs and limits; `examples/` contains only marked synthetic fixtures.
