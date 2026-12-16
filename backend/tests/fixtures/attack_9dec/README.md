# Attack documents, 9 Dec

Adversarial documents and probes built by the reviews of #587 (fleet fuel statements), #588 (utility bills, facility
placement) and #589 (packaging), kept so the failures they found cannot be merged again. `manifest.json` lists every case;
`backend/tests/services/test_attack_9dec.py` runs them (AI off, Textract off, no database, about 3 seconds, in the normal
backend-tests shard).

These are adversarial, not blind. They were written to break the readers, so they say nothing about how well the product
reads real client documents (the blind scorer gate does that). **Adding more is encouraged. Never loosen an expectation.**

## What is checked

Three kinds of case:

* `documents` (`docs/r587/route*`): the file goes through the real pipeline, "Accept all", and Setup facility placement
  (the manifest's `engagement`). Checked per document: no record on a wrong facility, no wrong category, no extra or
  double-counted record, and a held document (`type: held`) produces no counted record and is never typed as fleet fuel.
* `text_probes`: bill text handed to the electricity (`e`) or gas (`g`) reader (from `atk588*.py`). `expect.records` is the
  exact list of records (quantity, period); `expect.total` is for bills where how they split is open but what they add up
  to is not.
* `placement_probes`: a name, address and account number placed on a set of facilities (from `probe588.py`). `expect` is the
  facility id, or `null` for "left for a person".

A hold is never wrong: nothing counted passes unless the case says `must_read` (a review said it must be read). A missed read
is the scorer gate's business (`notes/test-corpus/scorer/gate.py`), not this test's.

## Known gaps

Where staging is still wrong, the manifest holds the CORRECT expectation plus `known_gap: {id, reason}` and the test is
`xfail(strict=True)`. When a fix lands the test XPASSes and fails: the fix deletes the `known_gap` entry. Open gaps:
`GAP-ELEC-RATE-AS-QTY` fixed in the electricity reader (this PR); `TABLE-AFTER-QTOTAL` still open. `GAP-GLUED-HYPHEN` and `R587-FP-WORDS` were fixed in #593, `GAP-DUP-LINE-WORDS` in #592 and `GAP-PLACE-CONTRADICT` in the 10 Dec stationary and table reader PR.

## Adding a case

* Document: drop the file under `docs/<review>/`, add an entry to `manifest.json` (`id`, `path`, `found_by` = which review,
  `expect` = type `mobile | stationary | electricity | held`, record count, quantities and units, facility name or
  `unplaced` / `choose`, category). Expect what is CORRECT; if staging differs, add `known_gap`.
* The expectation can be tightened (a held document that is now read right becomes a read with its quantities); it is never
  relaxed to make a change pass. If a change turns a held document into a counted record, either the change is wrong or the
  manifest gets the correct, stricter expectation.
* `test_manifest_is_complete` fails if a file under `docs/` is not listed.

Not included: probes of the earlier refrigerant / fuel-card total reviews (#571), and no probe files were found for #589
(its cases live in the blind packaging corpus).
