import {
  BOUNDARY_DOC,
  FACILITIES_DOC,
  FACTORS_DOC,
  PPA_DOC,
  WORKBOOK_DOC,
} from "../../demo-backend/methodologyData";
import type { FacilityRow, MethodologyState } from "../../types/methodology";

/**
 * Cascade Provisions' methodology as its 2025 GHG report states it (demo), laid out as the
 * sheet's rows. The company gives no value for Acquisitions and divestitures, Treatment of
 * leased space, or the estimation method, so those boxes do not show. It states no base year or
 * recalculation policy, so those show "Not detected".
 */

/** The document each box was read from, for its Source button. */
export const BOX_SOURCES: Record<string, { documentId: string; fileName: string }> = {
  period: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  approach: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  facilities: { documentId: FACILITIES_DOC.document_id, fileName: FACILITIES_DOC.file_name },
  excluded: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  acquisitions: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  leased: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  gases: { documentId: WORKBOOK_DOC.document_id, fileName: WORKBOOK_DOC.file_name },
  scopes: { documentId: WORKBOOK_DOC.document_id, fileName: WORKBOOK_DOC.file_name },
  scope1: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  location: { documentId: WORKBOOK_DOC.document_id, fileName: WORKBOOK_DOC.file_name },
  market: { documentId: WORKBOOK_DOC.document_id, fileName: WORKBOOK_DOC.file_name },
  instruments: { documentId: PPA_DOC.document_id, fileName: PPA_DOC.file_name },
  biogenic: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  exclusions: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  ef1: { documentId: FACTORS_DOC.document_id, fileName: FACTORS_DOC.file_name },
  ef2: { documentId: FACTORS_DOC.document_id, fileName: FACTORS_DOC.file_name },
  gwp: { documentId: WORKBOOK_DOC.document_id, fileName: WORKBOOK_DOC.file_name },
  calc: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
  base: { documentId: BOUNDARY_DOC.document_id, fileName: BOUNDARY_DOC.file_name },
};

const facility = (id: string, name: string, shares: [number, number, number], jv?: number): FacilityRow => ({
  id,
  name,
  shares: { "Equity Share": shares[0], "Financial Control": shares[1], "Operational Control": shares[2] },
  ...(jv !== undefined ? { jv } : {}),
  changedFrom: null,
  original: {},
});

export function initialMethodologyReview(): MethodologyState {
  return {
    v: 2,
    values: {
      period: { start: "2025-01-01", end: "2025-12-31" },
      approach: "Operational Control",
      excluded: "Stockton Cold Storage JV, not operated by Cascade Provisions.",
      acquisitions: "",
      leased: "",
      "gas:CO2": "Included",
      "gas:CH4": "Included",
      "gas:N2O": "Included",
      "gas:HFCs": "Included",
      "gas:PFCs": "Not mentioned",
      "gas:SF6": "Not mentioned",
      "gas:NF3": "Not mentioned",
      scopes: ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"],
      "s1:Stationary Combustion": "Yes",
      "s1:Mobile Combustion": "Yes",
      "s1:Process Emissions": "No",
      "s1:Fugitive Emissions": "Yes",
      "loc:Purchased Electricity": "Yes",
      "loc:Purchased Heating": "Yes",
      "loc:Purchased Steam": "Yes",
      "loc:Purchased Cooling": "No",
      "mkt:Purchased Electricity": "Yes",
      "mkt:Purchased Heating": "Yes",
      "mkt:Purchased Steam": "Yes",
      "mkt:Purchased Cooling": "No",
      instruments: "Green Power PPA, Tualatin Plant",
      "bio:Direct Biogenic": "No",
      "bio:Indirect Biogenic": "No",
      "excl:inventory": "Backup diesel generators at Tualatin Plant; no fuel records for 2025.",
      "excl:materiality": "",
      "calc:approach":
        "Activity data × emission factor. Stationary fuel from utility bills; mobile fuel from fleet fuel cards, with fleet mileage for CH₄ and N₂O; refrigerant from service records (quantity recharged × GWP); electricity, heat and steam from utility and supplier bills. Tualatin Plant PPA applied to market-based electricity; other sites use the eGRID subregion rate.",
      "calc:process": { text: "", link: "" },
      "calc:estimation": "",
      "calc:sources": { selected: ["Utility invoices", "Fuel cards", "Other"], other: "Refrigerant service records" },
      "base:year": "",
      "base:policy": "",
      "base:restatement": "",
    },
    previous: {},
    facilities: [
      facility("f-tualatin", "Tualatin Plant", [100, 100, 100]),
      facility("f-kent", "Kent Cannery", [100, 100, 100]),
      facility("f-modesto", "Modesto Bottling", [100, 100, 100]),
      facility("f-stockton", "Stockton Cold Storage JV", [50, 50, 0], 50),
    ],
    factors: {
      scope1: [{ id: "ef1-a", database: "U.S. EPA GHG Emission Factors Hub", year: "2025", issue: null, prev: [] }],
      scope2: [
        { id: "ef2-a", database: "U.S. EPA eGRID", year: "2023", issue: "Mismatch", prev: [] },
        { id: "ef2-b", database: "U.S. EPA eGRID", year: "2021", issue: "Mismatch", prev: [] },
        { id: "ef2-c", database: "U.S. EPA GHG Emission Factors Hub", year: "2025", issue: null, prev: [] },
        { id: "ef2-d", database: "Heat supplier emission factor statement (Tualatin Plant)", year: "2023", issue: null, prev: [] },
      ],
    },
    gwp: [{ id: "gwp-a", report: "IPCC Fifth Assessment Report (AR5)", horizon: "100-year", issue: null, prev: [] }],
    boxes: {},
    present: { instruments: true, acquisitions: false, leased: false, "calc:estimation": false, "calc:sources": true, "base:restatement": false },
    log: [],
  };
}

/** The state a new session starts from. */
export const emptyMethodologyReview = initialMethodologyReview;
