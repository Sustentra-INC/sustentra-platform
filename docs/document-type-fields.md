# Document types and the fields read from them

For Claire to check. A document placed as a type that has a field list gets its values read (a document matched to
several types, one of which has its own layout reader, is read as that one, so a certificate-like title on a bill does
not turn it into a certificate): Sustentra's rules read what a
document prints as `Label: value` or in a table column, and Sustentra's AI fills what the rules left empty (each value
with a quote that must be printed on the page it points to) or reads a field only it reads. A person accepts, edits or
rejects every value. Nothing here is used in a calculation yet: no category consumes these values, so they are read and
reviewable, and a calculation line is added only when a category is built for them.

The lists live in `reference-data/extraction-config/extraction_config_seed.json` (one row per field; `regulatory_field_id`
is Claire's Field_ID and `notes` names her sheet and row). A test (`backend/tests/services/test_field_lists.py`)
opens her two workbooks and checks that every cited row exists, holds that Field_ID, names the type, and lists the field.
`Stored status` is her Requirement_Level and Condition turned into core (Core, no Condition), conditional (Core with a
Condition) or optional (Recommended); a field only Sustentra's AI reads is stored as optional because no placeholder is
planned for it. Where a row differs from that, the `notes` of the seed row say why.

Rows are Claire's: D4 is `S2_Scope1_Data_Schema_v.1.xlsx` sheet `1_Schema`, D5 is `S2_Scope2_Data_Schema_v.1.xlsx` sheet
`S2_Schema` (row numbers are the sheet's own, header row 1). Fields whose Value_Origin is `assigned` and that are
Sustentra's own keys (`inventory_id`, `facility_id`, `reporting_period_ref`, `source_document_id`, `*_set_id`,
`mth_020_ref`, event, activity-record, group and system ids) are not read from a document. The unit of a quantity is the
unit printed with it (Claire's `*_unit` columns are not separate fields).

Known limits of this first version:

- A register or a log with many rows (equipment, assets, calibrations, CEMS intervals) is read as one record: the
  first value found per field. Row-by-row records need the per-record AI read, which is another developer's.
- No type below has a bespoke layout reader yet; the generic label and table reader plus Sustentra's AI read them.
  A bespoke reader for a common layout (a registry retirement statement, a facility list table) is a next step once
  we have real samples.

## Types that already had a field list (not changed)

| Type | Fields | Reader |
|---|---|---|
| `CT-S1-FUELQTY` stationary fuel | 12 | rules (own layout reader), then AI |
| `CT-S1-MOBFUEL` mobile fuel | 17 | rules (own layout reader), then AI |
| `CT-S2-ELEC` purchased electricity | 11 | rules (own layout reader), then AI |
| `CT-S2-THERMAL` steam, heat, cooling | 11 | rules (own layout reader), then AI |
| `CT-S1-REFRSVC` fluorinated gas service | 12 | rules (own layout reader), then AI |
| `CT-GHG-WORKBOOK` inventory workbook | 40 | rules (totals reader) |
| `CT-S1-METHODDOC` methodology statement | 40 | rules (totals reader) |

## Scope 2 market-based instruments

### Energy attribute certificate (`CT-S2-EAC`)

Claire's rows: D5 S2-INS-010/020/030/040/050/060/090, S2-SGN-040.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `instrument_id` | string | Core | core | D5 S2_Schema r45 S2-INS-010 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_registry_ref` | string | Core | core | D5 S2_Schema r45 S2-INS-010 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_type` | string | Core | core | D5 S2_Schema r46 S2-INS-020 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_quantity` | quantity (MWh, kWh, GWh) | Core | core | D5 S2_Schema r47 S2-INS-030 | Rules (Label: value), then Sustentra's AI if empty |
| `conveyed_emission_rate` | quantity (lb/MWh, kg/MWh, t/MWh, g/kWh…) | Core | core | D5 S2_Schema r48 S2-INS-040 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_vintage` | string | Core | core | D5 S2_Schema r49 S2-INS-050 | Rules (Label: value), then Sustentra's AI if empty |
| `generation_period_start` | date | Core | core | D5 S2_Schema r49 S2-INS-050 | Rules (Label: value), then Sustentra's AI if empty |
| `generation_period_end` | date | Core | core | D5 S2_Schema r49 S2-INS-050 | Rules (Label: value), then Sustentra's AI if empty |
| `sourcing_market` | string | Core | core | D5 S2_Schema r50 S2-INS-060 | Rules (Label: value), then Sustentra's AI if empty |
| `generation_technology` | string | Recommended | optional | D5 S2_Schema r53 S2-INS-090 | Rules (Label: value), then Sustentra's AI if empty |
| `generating_facility` | string | Recommended | optional | D5 S2_Schema r53 S2-INS-090 | Rules (Label: value), then Sustentra's AI if empty |
| `replacement_instrument_ref` | string | Core (conditional) | optional | D5 S2_Schema r75 S2-SGN-040 | Sustentra's AI |

### Power purchase agreement (`CT-S2-PPA`)

Claire's rows: D5 S2-INS-010/020/030/060.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `instrument_id` | string | Core | core | D5 S2_Schema r45 S2-INS-010 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_registry_ref` | string | Core | optional | D5 S2_Schema r45 S2-INS-010 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_type` | string | Core | core | D5 S2_Schema r46 S2-INS-020 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_quantity` | quantity (MWh, kWh, GWh) | Core | core | D5 S2_Schema r47 S2-INS-030 | Rules (Label: value), then Sustentra's AI if empty |
| `sourcing_market` | string | Core | core | D5 S2_Schema r50 S2-INS-060 | Rules (Label: value), then Sustentra's AI if empty |

### Supplier-specific emission rate (`CT-S2-SUPPFACTOR`)

Claire's rows: D5 S2-INS-010/020/040, S2-EFS-150.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `instrument_id` | string | Core | core | D5 S2_Schema r45 S2-INS-010 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_registry_ref` | string | Core | optional | D5 S2_Schema r45 S2-INS-010 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_type` | string | Core | core | D5 S2_Schema r46 S2-INS-020 | Rules (Label: value), then Sustentra's AI if empty |
| `conveyed_emission_rate` | quantity (lb/MWh, kg/MWh, t/MWh, g/kWh…) | Core | core | D5 S2_Schema r48 S2-INS-040 | Rules (Label: value), then Sustentra's AI if empty |
| `supplier_factor_delivered_basis` | string | Core (conditional) | optional | D5 S2_Schema r40 S2-EFS-150 | Sustentra's AI |
| `supplier_factor_offsets_excluded` | string | Core (conditional) | optional | D5 S2_Schema r40 S2-EFS-150 | Sustentra's AI |

### Chain-of-custody attestation (`CT-S2-COC`)

Claire's rows: D5 S2-INS-070/080, S2-QCR-100.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `retirement_status` | string | Core | core | D5 S2_Schema r51 S2-INS-070 | Rules (Label: value), then Sustentra's AI if empty |
| `retirement_date` | date | Core | core | D5 S2_Schema r51 S2-INS-070 | Rules (Label: value), then Sustentra's AI if empty |
| `retired_on_behalf_of` | string | Core | core | D5 S2_Schema r51 S2-INS-070 | Rules (Label: value), then Sustentra's AI if empty |
| `exclusive_claim_attested` | string | Core | optional | D5 S2_Schema r52 S2-INS-080 | Sustentra's AI |
| `assurance_reference` | string | Recommended | optional | D5 S2_Schema r64 S2-QCR-100 | Rules (Label: value), then Sustentra's AI if empty |

### Self-generation certificate sale (`CT-S2-SELFGEN`)

Claire's rows: D5 S2-MTR-047, S2-SGN-020/030.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `selfgen_attributes_sold` | string | Core (conditional) | optional | D5 S2_Schema r8 S2-MTR-047 | Sustentra's AI |
| `selfgen_consumed_quantity` | quantity (MWh, kWh, GWh) | Core (conditional) | conditional | D5 S2_Schema r73 S2-SGN-020 | Rules (Label: value), then Sustentra's AI if empty |
| `attributes_sold_quantity` | quantity (MWh, kWh, GWh) | Core (conditional) | conditional | D5 S2_Schema r74 S2-SGN-030 | Rules (Label: value), then Sustentra's AI if empty |
| `attribute_sale_ref` | string | Core (conditional) | conditional | D5 S2_Schema r74 S2-SGN-030 | Rules (Label: value), then Sustentra's AI if empty |

## Types with no field of Claire's anywhere (left unread, for her rules document)

| Type | Source-map gap |
|---|---|
| `CT-GHG-ORGBOUND` Organizational boundary documentation | read for Methodology Review only; no D4/D5 field points at it |
| `CT-GHG-BASEYEAR` Base-year and recalculation documentation | D12 rows 5, 7-21 only; no D4/D5 field (G-05, G-25) |
| `CT-S1-FGASPROC` Process fluorinated gas use | G-13 |
| `CT-S1-PROCMASS` Process material balance | G-13 |
| `CT-S1-PROCMEAS` Process emissions measurement | G-13 |
| `CT-S1-SRCEXCL` Source inclusion or exclusion justification | G-15 |
| `CT-S1-DATAQA` Inventory data quality or review record | G-15 |
| `CT-GHG-BOUNDAGREE` Boundary legal or contractual agreement | G-15 |
| `CT-S1-VENTFLARE` Venting, flaring or non-routine release | G-16 |
| `CT-S1-WASTEWTR` Waste or wastewater process activity | G-16 |
| `CT-S1-COALFUG` Coal mine or coal pile fugitives | G-16 |
| `CT-S1-MINECOMB` Mine combustion or explosives | G-16 |
