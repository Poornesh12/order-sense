# Judge calibration sets

Each file labels assistant replies `pass` / `fail` against one rubric in `../rubrics/`. `python -m evals
calibrate` asks the judge model to score every reply and reports its agreement with these labels. A rubric
gates scenarios only once agreement is **≥ 85 % on ≥ 20 labels** with the current judge model; until then
`llm_judge` results are shown as advisory.

**Status of the labels:** the first versions of these files were drafted by Claude (2026-12-24) from the
policy documents and the rubrics, so that the calibration flow can be exercised. **A person must review
every label before the judge is trusted for gating**: change `labelled_by` to your name when you have.
Good labels come from real replies: take thumbs-down replies from Admin → Assistant turns and add them here.
