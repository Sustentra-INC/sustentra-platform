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

The audit log records the field's name, never its text. The activity list shows a person's saves of one field, each
within 5 minutes of the next, as one row (`count`, `first_at`, `event_ids`); the audit log and the CSV keep every save.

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
Review does not need the Accept. An Accept is not listed by `GET .../signoffs`. A `sign` or `cancel` of the Accept
answers from its latest event: undoing it leaves none, whoever accepted before.

Both go stale as Verification's page sign-off does, and also when what the page shows changes:

| `stale_parts` | what changed |
|---|---|
| `settings` | also company name, engagement name, reporting period, regulation, methodology, assurance standard, data scope or assurance level (storing the default the page already showed is no change) |
| `lines` | also which calculation lines are shown as accepted |
| `findings` | a finding's row, label, sentence or status (not its cause or anything else the page does not show) |
| `conclusions` | a typed field's value |

A note on a document does not make this page stale.

### What the signer saw

`GET /api/v1/engagements/{engagement_id}/review-basis` answers `200 { "basis": "<fingerprint>" }`: of what the figures
are worked from and of the recalculation's figures. The page reads it before its figures. `503 figure_unavailable` when
they cannot be worked out.

The page sends `shown` with both Accept and Review:

```json
{ "basis": "…", "fields": { "conclusions": 3 }, "accepted": ["s1:stationary:…"],
  "findings": [{ "data_point_id": "vr:s1-stationary", "label": "…", "sentence": "…", "status": "…" }],
  "overview": { "company_name": "…", "engagement_name": "…", "period_start": "2024-01-01", "period_end": "2024-12-31",
                "regulation": "", "methodology": "…", "assurance_standard": "…", "data_scope": "…",
                "assurance_level": "…", "materiality": "5" } }
```

A field left out of `fields` counts as version 0. When any of it is not what would be signed:
`409 { "detail": "page_changed", "fields": ["conclusions"] }` (`fields`: the typed fields whose version differs) and
nothing is written. A `sign` of this page without `shown` is `422 shown_required`, and a name in `fields` that is not a
typed field is `422 invalid_shown`. A `cancel` needs no `shown`, and the other targets ignore it.
