# Extraction Config Seed (PR5)

This folder holds **versioned reference data** for extraction target generation.
It is committed to the repository (it is not a local sample and is not ignored).

## Files

- `extraction_config_seed.json` — a handwritten array of extraction configs for a
  small S1 utility/fuel pilot.

- `ai_fill_policy.json` — per document type and shape, where Sustentra's AI may fill a field the rules left empty
  (a type that is not listed is filled as before). It has a `source` note and is checked at startup; see
  `docs/backend_services.md`, "Where Sustentra's AI may fill a field".

## What this is

Each object follows the intent of `contracts/extraction_config.schema.json` and
describes **which field to attempt for a given classified document type** and
**how** (as metadata only). These are *instructions/target metadata*, not
extracted values.

PR5 does **not** extract any values. Extraction of values into
`extraction_candidate` records happens later, in PR6.

## Canonical types covered

The seed aligns `canonical_type_id` values to the real Vocabulary Library:

- `CT-S1-FUELQTY` — Stationary Fuel Consumption Record
- `CT-S1-MOBFUEL` — Mobile Fuel Consumption Record

The seed has since grown to the types listed in `docs/document-type-fields.md` (type, fields, Claire's source row for
each field, and which reader reads it). A field's `regulatory_field_id` is Claire's Field_ID. Rows are added by hand
in a PR with a test that checks the cited row of her schema.

## Status and versioning

- `population_status` is `provisional` for all seed rows.
- `version` is `v0.1`.

These configs are seed-only and provisional. `field_id` and `regulatory_field_id`
values should be aligned to the regulatory/product schema and the Vocabulary
Library in a later PR.

## Do not

- Do not place local, private sample documents here.
- Do not add secrets.
- Do not implement extraction logic here; this is configuration data only.
