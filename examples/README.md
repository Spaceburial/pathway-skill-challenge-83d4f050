# Marked synthetic examples

These files are software fixtures, not formal benchmark inputs, precomputed answers, or biological references. `create/` contains the minimal source workorder; `reviewed_graph.json` demonstrates the reviewed intermediate representation. `edit_source.txt` is an SVG fixture stored with a text extension solely to comply with submission resource rules; the self-test copies it to a runtime `.svg` before editing.

Run from the Skill root:

```sh
python3 run.py prepare --case examples/create/case.json --task examples/create/task.md --input-dir examples/create --work /tmp/pathway-work --out /tmp/pathway-out
python3 run.py build --case examples/create/case.json --task examples/create/task.md --input-dir examples/create --graph examples/reviewed_graph.json --work /tmp/pathway-work --out /tmp/pathway-out
```

The reviewed fixture sets both review flags to demonstrate a final successful software run. In actual use, set `_review.scientific=true` only after reading the originals, first build with `_review.visual=false`, inspect the real PNG/SVG, then set the visual flag and rebuild. `python3 selftest.py` additionally tests missing input, malformed relations, source-preserving editing and repeatability in temporary directories.
