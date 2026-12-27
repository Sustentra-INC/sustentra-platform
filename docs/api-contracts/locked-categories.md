# Locked categories (BE-14) `[live on staging]`

An engagement can enable only some emission categories (`settings.enabledCategories`, `null` = all). A category that is not enabled is **locked**: visible, documents can still be filed, read, commented and requested, but nothing there produces numbers.

## What the UI must show

A locked category, line, node or output means "Not in scope for this engagement". It must never read "0", "0.0", "No reviewed evidence" or "complete".

| Where | Locked | Partly locked |
|---|---|---|
| `GET engagement` | `categories: [{key, label, enabled: false}]`, `enabledCategories` (list, or `null` for all) | n/a |
| Evidence tree, Requests tree | category node `locked: true` | n/a |
| `calculation_lines[]` | stub: `locked: true`, `status: "locked"`, `results: null`, `records: <n>`, no steps | every line carries `locked` (false when not locked) |
| `rollup.categories.<source>` | `status: "locked"`, `locked: true` | n/a |
| `rollup.nodes.<key>` | `locked: true`, `status: "locked"`, `co2e_t: null`, `gases: null`, `lower_bound: null` | `status: "partial"`, `excludes_locked: [category keys]`, figure kept |
| `rollup.final_outputs[]` | `status: "locked"`, `locked: true`, `completeness: "locked"`, `recalculated`, `difference`, `difference_pct` all `null` | `completeness: "partial"`, `excludes_locked`; a judged status becomes `incomplete` with reason `locked_categories_excluded` |
| `nodes.<key>.terms[]` | `status: "locked"`, `co2e_t: null` | `status: "partial"`, `excludes_locked` |
| `scope_totals.<scope>` | `null` when everything in it is locked | `excludes_locked: [...]` |

Wherever `excludes_locked` (category keys) appears it is followed by `excludes_locked_names`: the display labels of the same categories, same order and length (`["Mobile combustion", "Fugitive emissions"]`). Show those; do not keep a label table. Absent when `excludes_locked` is.

`locked_categories` (sorted list) is on the recalculation response only when something is locked. Certificates do not apply while `contractual` is locked, so market-based has no covered part (and, with no residual mix factor, no figure) and `excludes_locked` says `["contractual"]`.

## Errors

- 409 `category_locked`: a calculation-line decision, placing a document into a locked line, or accepting/editing a value of a document placed in a locked category. Rejecting and "needs more evidence" are allowed. Accept-all does not fail: it skips those values with reason `category_locked`.
- 409 `category_check_failed`: the single accept could not read the lock state. Nothing was saved; retry.
- 409 `busy_try_again`: a lock wait timed out; retry.
- 422 `unknown_category`, `no_category_enabled`, `invalid_enabled_categories` when saving `enabledCategories`.

Full request and response shapes are in PR #400's `## API contract`; the changelog entry is in [changelog.md](changelog.md).
