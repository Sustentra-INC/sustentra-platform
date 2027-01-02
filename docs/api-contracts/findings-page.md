# Findings and conclusions (PRO-198)

The typed fields and the review trail of the Findings and conclusions page. The page's figures come from
`GET .../recalculation` and `GET .../evidence-tree`, as Verification's do. Every route: signed in, the engagement's
organisation or a provider admin (`404 engagement_not_found` otherwise).

## The typed fields

Text fields: `materiality_notes`, `methodology_summary`, `methodology_inventory_boundary`, `methodology_method`,
`methodology_base_year`, `verification_observations`, `significant_judgment`, `limitations`, `subsequent_events`,
`conclusions` (at most 20,000 characters, kept as typed). Number fields: `corrected_location`,
`uncorrected_location`, `corrected_market`, `uncorrected_market` (mtCO₂e; commas as thousands separators are removed,
U+2212 reads as a minus, `""` clears).

They are `workpaper_items` rows of the kind `findings_field` (migration 0067). The generic workpaper-items routes
neither list nor write that kind, and it is in no export, Ask Sustentra lookup or other page's sign-off.

### GET /api/v1/engagements/{engagement_id}/findings-fields

`200 { "items": [ { "field": "conclusions", "value": "…", "version": 1, "updated_by": "Dana Lee", "updated_at": "…" } ] }`.
A field nobody has saved is not listed.

### PUT /api/v1/engagements/{engagement_id}/findings-fields/{field}

Write roles only (`403` for a provider admin). Body `{ "value": "…", "base_version": 0 }`: the version the editor
started from, 0 for a field never saved. `200` with the field. Saving the stored value again changes nothing (no new
`version`, who or when), so a save whose answer was lost can be sent again.

- `409 { "detail": "field_changed", "current": {field…} }`: someone else saved since `base_version`; nothing written.
- `409 engagement_archived`.
- `422 invalid_field`, `invalid_value` (a NUL or a lone surrogate), `invalid_number`, `value_too_long`.

The audit log records the field's name, never its text.

## GET /api/v1/engagements/{engagement_id}/review-trail

`200 { "items": [ { "page": "supporting_documents", "accepted": [person…] | null, "reviewed": [person…] } ] }`, in the
order `supporting_documents`, `methodology_review`, `verification`, `findings_and_conclusions`. A person is
`{ name, initials, user_id, at, mine, stale, stale_reason, stale_parts }`: each once per list, `at` their latest date,
`stale` when any of their standing signatures there is. Read from the stored sign-offs:

| page | accepted | reviewed |
|---|---|---|
| `supporting_documents` | standing summary-document Accepts | summary-document and evidence-line sign-offs |
| `methodology_review` | `null`: no stored sign-off is an Accept of it | the page sign-off |
| `verification` | calculation-line Accepts | page and block sign-offs |
| `findings_and_conclusions` | the page's Accept | the page sign-off |

## The page's Accept and Review

`POST .../signoffs` with `target_type: "page"`, `target_key: "findings_and_conclusions"`. `role: "reviewer"` is the
Review; `role: "preparer"` is the page's Accept (only this page and summary documents have one). One Accept stands at a
time (`409 already_signed`), anyone with write access may cancel it, and an outdated one is replaced by a new `sign`.
Review does not need the Accept. Both go stale as Verification's page sign-off does, and also on a changed registered
finding (`stale_parts: ["findings"]`) or typed field (`["conclusions"]`). An Accept is not listed by `GET .../signoffs`.
