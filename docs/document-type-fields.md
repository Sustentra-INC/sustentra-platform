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
| `CT-S1-MOBFUEL` mobile fuel | 17 | rules (own layout reader), then AI (see "Vehicle fuel cards" below) |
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

## Scope 1 fleet and fugitive

### Mobile transport activity record (`CT-S1-TRANSACT`)

Claire's rows: D4 S1-MOB-050/120/280/300/420.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `vehicle_or_equipment_id` | string | Core | core | D4 1_Schema r82 S1-MOB-420 | Rules (Label: value), then Sustentra's AI if empty |
| `distance_traveled` | quantity (mi, km) | Core (conditional) | conditional | D4 1_Schema r52 S1-MOB-050; D4 1_Schema r59 S1-MOB-120 | Rules (Label: value), then Sustentra's AI if empty |
| `odometer_start` | quantity (mi, km) | Core | conditional | D4 1_Schema r59 S1-MOB-120 | Rules (Label: value), then Sustentra's AI if empty |
| `odometer_end` | quantity (mi, km) | Core | conditional | D4 1_Schema r59 S1-MOB-120 | Rules (Label: value), then Sustentra's AI if empty |
| `operating_hours` | quantity (hr, h, hours, min) | Core | conditional | D4 1_Schema r59 S1-MOB-120; D4 1_Schema r70 S1-MOB-280 | Rules (Label: value), then Sustentra's AI if empty |
| `activity_period_start` | date | Core | core | D4 1_Schema r59 S1-MOB-120 | Rules (Label: value), then Sustentra's AI if empty |
| `activity_period_end` | date | Core | core | D4 1_Schema r59 S1-MOB-120 | Rules (Label: value), then Sustentra's AI if empty |
| `horsepower_hours` | quantity (hp-hr, hp-h, hphr) | Core (conditional) | optional | D4 1_Schema r70 S1-MOB-280 | Sustentra's AI |
| `ton_miles` | quantity (ton-mi, ton-miles, t-km, tonne-km) | Core (conditional) | optional | D4 1_Schema r70 S1-MOB-280 | Sustentra's AI |
| `fuel_consumption_rate` | quantity (gal/hr, L/hr, gal/h, L/h…) | Core (conditional) | conditional | D4 1_Schema r70 S1-MOB-280 | Rules (Label: value), then Sustentra's AI if empty |
| `idling_duration` | quantity (hr, h, hours, min) | Recommended (conditional) | optional | D4 1_Schema r72 S1-MOB-300 | Rules (Label: value), then Sustentra's AI if empty |
| `idling_fuel_rate` | quantity (gal/hr, L/hr, gal/h, L/h…) | Recommended (conditional) | optional | D4 1_Schema r72 S1-MOB-300 | Sustentra's AI |
| `idling_fuel_quantity` | quantity (gal, L, kg) | Recommended (conditional) | optional | D4 1_Schema r72 S1-MOB-300 | Sustentra's AI |

### Owned or controlled mobile asset register (`CT-S1-MOBASSET`)

Claire's rows: D4 S1-MOB-100/260/400.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `vehicle_or_equipment_id` | string | Core | core | D4 1_Schema r57 S1-MOB-100 | Rules (Label: value), then Sustentra's AI if empty |
| `facility_name` | string | Core | optional | D4 1_Schema r57 S1-MOB-100 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `vehicle_type` | string | Core | optional | D4 1_Schema r80 S1-MOB-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `model_year` | integer | Core | core | D4 1_Schema r80 S1-MOB-400 | Rules (Label: value), then Sustentra's AI if empty |
| `fuel_type` | string | Core | optional | D4 1_Schema r80 S1-MOB-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `location` | string | Core | optional | D4 1_Schema r80 S1-MOB-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `operating_status` | string | Core | optional | D4 1_Schema r80 S1-MOB-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `fleet_group` | string | Core | optional | D4 1_Schema r80 S1-MOB-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `mobile_source_class` | string | Core | optional | D4 1_Schema r80 S1-MOB-400 | Sustentra's AI |
| `fuel_economy_value` | quantity (mpg, km/L, L/100km, mi/gal) | Core (conditional) | conditional | D4 1_Schema r68 S1-MOB-260 | Rules (Label: value), then Sustentra's AI if empty |
| `fuel_economy_source` | string | Core (conditional) | optional | D4 1_Schema r68 S1-MOB-260 | Sustentra's AI |

### Fluorinated gas equipment inventory (`CT-S1-FGASINV`)

Claire's rows: D4 S1-FUG-010/050/100/270/400 (FUG-510/520 are system keys, not read).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `equipment_id` | string | Core | core | D4 1_Schema r98 S1-FUG-100 | Rules (Label: value), then Sustentra's AI if empty |
| `facility_name` | string | Core | optional | D4 1_Schema r98 S1-FUG-100 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `equipment_type` | string | Core | optional | D4 1_Schema r121 S1-FUG-400; D4 1_Schema r89 S1-FUG-010; D4 1_Schema r93 S1-FUG-050 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `gas_type` | string | Core | optional | D4 1_Schema r121 S1-FUG-400; D4 1_Schema r89 S1-FUG-010; D4 1_Schema r93 S1-FUG-050 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `nameplate_capacity` | quantity (lb, kg, t) | Core | core | D4 1_Schema r121 S1-FUG-400 | Rules (Label: value), then Sustentra's AI if empty |
| `location` | string | Core | optional | D4 1_Schema r121 S1-FUG-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `installation_date` | date | Core | core | D4 1_Schema r121 S1-FUG-400 | Rules (Label: value), then Sustentra's AI if empty |
| `retirement_date` | date | Core | core | D4 1_Schema r121 S1-FUG-400 | Rules (Label: value), then Sustentra's AI if empty |
| `operating_status` | string | Core | optional | D4 1_Schema r121 S1-FUG-400 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `equipment_count` | integer | Core (conditional) | conditional | D4 1_Schema r89 S1-FUG-010; D4 1_Schema r93 S1-FUG-050 | Rules (Label: value), then Sustentra's AI if empty |
| `total_charge_capacity` | quantity (lb, kg, t) | Core (conditional) | conditional | D4 1_Schema r89 S1-FUG-010; D4 1_Schema r93 S1-FUG-050 | Rules (Label: value), then Sustentra's AI if empty |
| `fixed_or_portable` | string | Core (conditional) | optional | D4 1_Schema r93 S1-FUG-050 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `new_equipment_charge` | quantity (lb, kg, t) | Core (conditional) | optional | D4 1_Schema r89 S1-FUG-010 | Sustentra's AI |
| `time_in_service_years` | quantity (years, yr, yrs) | Core (conditional) | optional | D4 1_Schema r89 S1-FUG-010 | Sustentra's AI |
| `disposed_equipment_capacity` | quantity (lb, kg, t) | Core (conditional) | optional | D4 1_Schema r89 S1-FUG-010 | Sustentra's AI |
| `new_equipment_capacity` | quantity (lb, kg, t) | Core (conditional) | optional | D4 1_Schema r115 S1-FUG-270 | Sustentra's AI |
| `retrofit_to_gas_capacity` | quantity (lb, kg, t) | Core (conditional) | optional | D4 1_Schema r115 S1-FUG-270 | Sustentra's AI |
| `retiring_equipment_capacity` | quantity (lb, kg, t) | Core (conditional) | optional | D4 1_Schema r115 S1-FUG-270 | Sustentra's AI |
| `retrofit_away_capacity` | quantity (lb, kg, t) | Core (conditional) | optional | D4 1_Schema r115 S1-FUG-270 | Sustentra's AI |

### Electrical equipment SF6 record (`CT-S1-ELECSF6`)

Claire's rows: D4 S1-FUG-130/140/430/440 (all Recommended; FUG-440 ids are system keys, not read).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `equipment_id` | string | Recommended | optional | D4 1_Schema r101 S1-FUG-130 | Rules (Label: value), then Sustentra's AI if empty |
| `equipment_type` | string | Recommended | optional | D4 1_Schema r124 S1-FUG-430 | Rules (Label: value), then Sustentra's AI if empty |
| `location` | string | Recommended | optional | D4 1_Schema r124 S1-FUG-430 | Rules (Label: value), then Sustentra's AI if empty |
| `sf6_nameplate_capacity` | quantity (lb, kg, t) | Recommended | optional | D4 1_Schema r124 S1-FUG-430 | Rules (Label: value), then Sustentra's AI if empty |
| `operating_status` | string | Recommended | optional | D4 1_Schema r124 S1-FUG-430 | Rules (Label: value), then Sustentra's AI if empty |
| `event_date` | date | Recommended | optional | D4 1_Schema r102 S1-FUG-140 | Rules (Label: value), then Sustentra's AI if empty |
| `sf6_added` | quantity (lb, kg, t) | Recommended | optional | D4 1_Schema r102 S1-FUG-140 | Rules (Label: value), then Sustentra's AI if empty |
| `sf6_removed` | quantity (lb, kg, t) | Recommended | optional | D4 1_Schema r102 S1-FUG-140 | Rules (Label: value), then Sustentra's AI if empty |
| `sf6_recovered` | quantity (lb, kg, t) | Recommended | optional | D4 1_Schema r102 S1-FUG-140 | Rules (Label: value), then Sustentra's AI if empty |

### Equipment leak inspection or repair record (`CT-S1-EQUIPLEAK`)

Claire's rows: D4 S1-FUG-150/450 (both Recommended; FUG-450 ids other than component and equipment are system keys).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `component_id` | string | Recommended | optional | D4 1_Schema r126 S1-FUG-450 | Rules (Label: value), then Sustentra's AI if empty |
| `equipment_id` | string | Recommended | optional | D4 1_Schema r126 S1-FUG-450 | Rules (Label: value), then Sustentra's AI if empty |
| `gas_stream` | string | Recommended | optional | D4 1_Schema r103 S1-FUG-150 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `inspection_date` | date | Recommended | optional | D4 1_Schema r103 S1-FUG-150 | Rules (Label: value), then Sustentra's AI if empty |
| `leak_detection_method` | string | Recommended | optional | D4 1_Schema r103 S1-FUG-150 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `measured_leak_rate` | quantity (ppm, ppmv, scfh, kg/h…) | Recommended | optional | D4 1_Schema r103 S1-FUG-150 | Rules (Label: value), then Sustentra's AI if empty |
| `repair_date` | date | Recommended | optional | D4 1_Schema r103 S1-FUG-150 | Rules (Label: value), then Sustentra's AI if empty |
| `repair_status` | string | Recommended | optional | D4 1_Schema r103 S1-FUG-150 | Sustentra's AI (a register is read row by row by the AI, not by label) |

### Gas transport, storage or processing fugitives record (`CT-S1-GASFUG`)

Claire's rows: D4 S1-FUG-180/190 (both Recommended).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `equipment_id` | string | Recommended | optional | D4 1_Schema r106 S1-FUG-180 | Rules (Label: value), then Sustentra's AI if empty |
| `equipment_type` | string | Recommended | optional | D4 1_Schema r107 S1-FUG-190 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `location` | string | Recommended | optional | D4 1_Schema r107 S1-FUG-190 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `gas_stream` | string | Recommended | optional | D4 1_Schema r107 S1-FUG-190 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `operating_status` | string | Recommended | optional | D4 1_Schema r107 S1-FUG-190 | Sustentra's AI (a register is read row by row by the AI, not by label) |

## Facility list, factors, fuel properties, monitoring and process

### Facility and site inventory (`CT-GHG-FACSRCLIST`)

Claire's rows: D4 S1-STC-100/420.

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `equipment_id` | string | Core | core | D4 1_Schema r11 S1-STC-100 | Rules (Label: value), then Sustentra's AI if empty |
| `facility_name` | string | Core | optional | D4 1_Schema r11 S1-STC-100 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `equipment_type` | string | Core | optional | D4 1_Schema r36 S1-STC-420 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `source_name` | string | Core | optional | D4 1_Schema r36 S1-STC-420 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `fuel_type` | string | Core | optional | D4 1_Schema r36 S1-STC-420 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `rated_capacity` | quantity (MMBtu/hr, Btu/hr, kW, MW…) | Core | core | D4 1_Schema r36 S1-STC-420 | Rules (Label: value), then Sustentra's AI if empty |
| `location` | string | Core | optional | D4 1_Schema r36 S1-STC-420 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `operating_status` | string | Core | optional | D4 1_Schema r36 S1-STC-420 | Sustentra's AI (a register is read row by row by the AI, not by label) |

### Emission factor selection record (`CT-S1-EFREF`)

Claire's rows: D4 S1-STC-030/200, S1-MOB-030/060/080/220, S1-FUG-020/060 (S1-STC-260 is deprecated; ids S1-STC-530, MOB-480, FUG-540 are system keys).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `emission_factor_co2` | quantity (kg/MMBtu, g/MMBtu, kg/gal, g/gal…) | Core (conditional) | conditional | D4 1_Schema r4 S1-STC-030; D4 1_Schema r16 S1-STC-200; D4 1_Schema r50 S1-MOB-030; D4 1_Schema r64 S1-MOB-220 | Rules (Label: value), then Sustentra's AI if empty |
| `emission_factor_ch4` | quantity (kg/MMBtu, g/MMBtu, kg/gal, g/gal…) | Core (conditional) | conditional | D4 1_Schema r4 S1-STC-030; D4 1_Schema r16 S1-STC-200; D4 1_Schema r53 S1-MOB-060; D4 1_Schema r55 S1-MOB-080 | Rules (Label: value), then Sustentra's AI if empty |
| `emission_factor_n2o` | quantity (kg/MMBtu, g/MMBtu, kg/gal, g/gal…) | Core (conditional) | conditional | D4 1_Schema r4 S1-STC-030; D4 1_Schema r16 S1-STC-200; D4 1_Schema r53 S1-MOB-060; D4 1_Schema r55 S1-MOB-080 | Rules (Label: value), then Sustentra's AI if empty |
| `ef_source` | string | Core (conditional) | conditional | D4 1_Schema r4 S1-STC-030; D4 1_Schema r16 S1-STC-200; D4 1_Schema r50 S1-MOB-030 | Rules (Label: value), then Sustentra's AI if empty |
| `ef_vintage` | string | Core (conditional) | conditional | D4 1_Schema r4 S1-STC-030; D4 1_Schema r16 S1-STC-200; D4 1_Schema r50 S1-MOB-030 | Rules (Label: value), then Sustentra's AI if empty |
| `factor_vehicle_type` | string | Core (conditional) | conditional | D4 1_Schema r53 S1-MOB-060 | Rules (Label: value), then Sustentra's AI if empty |
| `factor_model_year` | string | Core (conditional) | conditional | D4 1_Schema r53 S1-MOB-060 | Rules (Label: value), then Sustentra's AI if empty |
| `factor_equipment_type` | string | Core (conditional) | conditional | D4 1_Schema r55 S1-MOB-080 | Rules (Label: value), then Sustentra's AI if empty |
| `factor_fuel_type` | string | Core (conditional) | conditional | D4 1_Schema r55 S1-MOB-080 | Rules (Label: value), then Sustentra's AI if empty |
| `assembly_loss_factor` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r90 S1-FUG-020 | Rules (Label: value), then Sustentra's AI if empty |
| `annual_leak_rate` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r90 S1-FUG-020 | Rules (Label: value), then Sustentra's AI if empty |
| `disposal_remaining_pct` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r90 S1-FUG-020 | Rules (Label: value), then Sustentra's AI if empty |
| `recovery_efficiency` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r90 S1-FUG-020 | Rules (Label: value), then Sustentra's AI if empty |
| `fixed_system_emission_factor` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r94 S1-FUG-060 | Rules (Label: value), then Sustentra's AI if empty |
| `portable_system_emission_factor` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r94 S1-FUG-060 | Rules (Label: value), then Sustentra's AI if empty |

### Fuel property or analysis record (`CT-S1-FUELPROP`)

Claire's rows: D4 S1-STC-020/240/280/300, S1-MOB-020/240/310 (S1-STC-510 ids are system keys).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `hhv_value` | quantity (Btu/gal, MMBtu/gal, Btu/scf, MMBtu/scf…) | Core (conditional) | conditional | D4 1_Schema r3 S1-STC-020; D4 1_Schema r49 S1-MOB-020 | Rules (Label: value), then Sustentra's AI if empty |
| `hhv_source` | string | Core (conditional) | conditional | D4 1_Schema r3 S1-STC-020; D4 1_Schema r49 S1-MOB-020 | Rules (Label: value), then Sustentra's AI if empty |
| `carbon_content_value` | quantity (kg C/kg, kg C/gal, lb C/gal, wt %…) | Core (conditional) | conditional | D4 1_Schema r20 S1-STC-240; D4 1_Schema r66 S1-MOB-240 | Rules (Label: value), then Sustentra's AI if empty |
| `carbon_content_source` | string | Core (conditional) | conditional | D4 1_Schema r20 S1-STC-240; D4 1_Schema r66 S1-MOB-240 | Rules (Label: value), then Sustentra's AI if empty |
| `sampling_frequency` | string | Core (conditional) | optional | D4 1_Schema r3 S1-STC-020; D4 1_Schema r20 S1-STC-240 | Sustentra's AI |
| `fuel_biogenic_fraction` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r26 S1-STC-300 | Rules (Label: value), then Sustentra's AI if empty |
| `fuel_fossil_fraction` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r26 S1-STC-300 | Rules (Label: value), then Sustentra's AI if empty |
| `biofuel_blend_pct` | percentage (%) | Core (conditional) | conditional | D4 1_Schema r73 S1-MOB-310 | Rules (Label: value), then Sustentra's AI if empty |
| `blend_source` | string | Core (conditional) | optional | D4 1_Schema r73 S1-MOB-310 | Sustentra's AI |
| `gas_component` | string | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |
| `mole_fraction` | number | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |
| `molecular_weight` | quantity (g/mol, kg/kmol, lb/lbmol) | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |
| `carbon_fraction` | number | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |
| `molar_conversion_factor` | quantity (scf/lbmol, m3/kmol, L/mol) | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |
| `gas_temperature` | quantity (C, F, K, degC…) | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |
| `gas_pressure` | quantity (kPa, psi, psia, atm…) | Core (conditional) | optional | D4 1_Schema r24 S1-STC-280 | Sustentra's AI |

### Direct emissions monitoring (CEMS) record (`CT-S1-DIRMON`)

Claire's rows: D4 S1-STC-050/400/470 (record, inventory, period and source-document ids are system keys).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `monitor_id` | string | Core (conditional) | conditional | D4 1_Schema r34 S1-STC-400 | Rules (Label: value), then Sustentra's AI if empty |
| `equipment_id` | string | Core (conditional) | conditional | D4 1_Schema r34 S1-STC-400 | Rules (Label: value), then Sustentra's AI if empty |
| `measurement_timestamp` | string | Core (conditional) | optional | D4 1_Schema r6 S1-STC-050 | Sustentra's AI (a register is read row by row by the AI, not by label) |
| `co2_concentration` | quantity (%, ppm, ppmv) | Core (conditional) | conditional | D4 1_Schema r6 S1-STC-050 | Rules (Label: value), then Sustentra's AI if empty |
| `o2_concentration` | quantity (%, ppm, ppmv) | Core (conditional) | conditional | D4 1_Schema r6 S1-STC-050 | Rules (Label: value), then Sustentra's AI if empty |
| `flue_gas_flow_rate` | quantity (scfh, scfm, dscfh, dscfm…) | Core (conditional) | conditional | D4 1_Schema r6 S1-STC-050 | Rules (Label: value), then Sustentra's AI if empty |
| `operating_time` | quantity (hr, h, hours, min) | Core (conditional) | conditional | D4 1_Schema r6 S1-STC-050 | Rules (Label: value), then Sustentra's AI if empty |

### On-site generation operations record (`CT-S1-ONSGEN`)

Claire's rows: D4 S1-STC-220 only (fuel in and energy out have no source in Claire's documents: G-14).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `operating_hours` | quantity (hr, h, hours, min) | Core (conditional) | conditional | D4 1_Schema r18 S1-STC-220 | Rules (Label: value), then Sustentra's AI if empty |
| `hourly_fuel_consumption_rate` | quantity (gal/hr, L/hr, gal/h, L/h…) | Core (conditional) | conditional | D4 1_Schema r18 S1-STC-220 | Rules (Label: value), then Sustentra's AI if empty |

### Measurement calibration record (`CT-S1-MEASCAL`)

Claire's rows: D4 S1-STC-120/440 (both Recommended; inventory id is a system key).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `instrument_id` | string | Recommended | optional | D4 1_Schema r38 S1-STC-440 | Rules (Label: value), then Sustentra's AI if empty |
| `equipment_id` | string | Recommended | optional | D4 1_Schema r38 S1-STC-440 | Rules (Label: value), then Sustentra's AI if empty |
| `certificate_id` | string | Recommended | optional | D4 1_Schema r38 S1-STC-440 | Rules (Label: value), then Sustentra's AI if empty |
| `instrument_type` | string | Recommended | optional | D4 1_Schema r13 S1-STC-120 | Rules (Label: value), then Sustentra's AI if empty |
| `calibration_date` | date | Recommended | optional | D4 1_Schema r13 S1-STC-120 | Rules (Label: value), then Sustentra's AI if empty |
| `calibration_result` | string | Recommended | optional | D4 1_Schema r13 S1-STC-120 | Rules (Label: value), then Sustentra's AI if empty |
| `calibration_status` | string | Recommended | optional | D4 1_Schema r13 S1-STC-120 | Rules (Label: value), then Sustentra's AI if empty |

### Process production or activity record (`CT-S1-PROCACT`)

Claire's rows: D4 S1-PRC-010/020 (identity only: no method and no inputs, G-13).

| Field | Value | Claire's level (Condition) | Stored status | Claire's source (sheet, row, Field_ID) | Read by |
|---|---|---|---|---|---|
| `process_source_id` | string | Core | core | D4 1_Schema r136 S1-PRC-010 | Rules (Label: value), then Sustentra's AI if empty |
| `facility_name` | string | Core | core | D4 1_Schema r136 S1-PRC-010 | Rules (Label: value), then Sustentra's AI if empty |
| `equipment_id` | string | Core | core | D4 1_Schema r136 S1-PRC-010 | Rules (Label: value), then Sustentra's AI if empty |
| `process_type` | string | Core | core | D4 1_Schema r137 S1-PRC-020 | Rules (Label: value), then Sustentra's AI if empty |
| `product_or_material` | string | Core | core | D4 1_Schema r137 S1-PRC-020 | Rules (Label: value), then Sustentra's AI if empty |
| `expected_gases` | string | Core | optional | D4 1_Schema r137 S1-PRC-020 | Sustentra's AI |
| `location` | string | Core | core | D4 1_Schema r137 S1-PRC-020 | Rules (Label: value), then Sustentra's AI if empty |
| `operating_status` | string | Core | core | D4 1_Schema r137 S1-PRC-020 | Rules (Label: value), then Sustentra's AI if empty |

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

## Vehicle fuel cards (`CT-S1-MOBFUEL`): blend, transaction id, fuelling location

These fields were already on the list; the 25 Nov test found them missing on fuel cards because the rules did not read
common card layouts. Rows are Claire's: D4 `1_Schema` r58 S1-MOB-110 (`merchant_or_supplier`, `fueling_location`),
r81 S1-MOB-410 (`transaction_id`, Value_Origin assigned, so the id the document prints is kept as the reference to the
transaction), r73 S1-MOB-310 (`biofuel_blend_pct`, which she places on the fuel property record `CT-S1-FUELPROP`; no row
of hers puts it on the mobile fuel type, so its `regulatory_field_id` stays empty).

| Field | Read by the rules from | Then |
|---|---|---|
| `biofuel_blend_pct` | the product ("B20 Biodiesel", "Diesel B5", "BD20", "B-20", "20% biodiesel", "Unleaded E10", "10% ethanol", "E85"), else the line's own Blend column, else a blend the document states once ("Biodiesel blend: B20") if it is the same fuel family | Sustentra's AI |
| `transaction_id` | a column or label: Transaction / Trans / Txn ID or #, Reference or Ref No, Receipt, Ticket, Sale No, Slip, Auth or Approval Code | Sustentra's AI |
| `fueling_location` | a Location, City, Site City, Merchant City or Address column (with the station name where the statement prints one); on a single pump receipt, its street or "City, ST" line. A statement letterhead address is never a location | Sustentra's AI |

The blend is a percent (empty when the document prints none, never 0). The fuel component is kept on the candidate's
`source_reference.biofuel` as `{"blend_pct": 20, "base": "diesel", "bio": "biodiesel"}`. The fuel type and the quantity
of a line are not changed. A line like "20% biodiesel" keeps the fuel type it had (`biodiesel`); whether such a line is
diesel with a blend share is a calculation decision for Claire (TODO), as is the biofuel split for emissions.
