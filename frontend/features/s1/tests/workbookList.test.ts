import { describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/api", () => ({ api: vi.fn() }));

import { api } from "../../../lib/api";
import { isWorkbookFile, listWorkbookDocuments } from "../api/calcTrace";

const XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

describe("which stored files are workbooks", () => {
  it("accepts .xlsx and .xls", () => {
    expect(isWorkbookFile("a.xlsx")).toBe(true);
    expect(isWorkbookFile("a.xls")).toBe(true);
  });
  it("accepts .xlsm", () => expect(isWorkbookFile("macro.xlsm")).toBe(true));
  it("accepts upper and mixed case extensions", () => {
    expect(isWorkbookFile("REPORT.XLSX")).toBe(true);
    expect(isWorkbookFile("Report.XlSm")).toBe(true);
    expect(isWorkbookFile("old.XLS")).toBe(true);
  });
  it("accepts a file with no extension but a spreadsheet MIME type", () => {
    expect(isWorkbookFile("fuel-log", XLSX)).toBe(true);
    expect(isWorkbookFile("fuel-log", `${XLSX}; charset=binary`)).toBe(true);
    expect(isWorkbookFile("fuel-log", "application/vnd.ms-excel")).toBe(true);
    expect(isWorkbookFile("fuel-log", "application/vnd.ms-excel.sheet.macroEnabled.12")).toBe(true);
  });
  it("rejects other files", () => {
    expect(isWorkbookFile("bill.pdf", "application/pdf")).toBe(false);
    expect(isWorkbookFile("data.csv", "text/csv")).toBe(false);
    expect(isWorkbookFile("notes", null)).toBe(false);
    expect(isWorkbookFile(null)).toBe(false);
  });
  it("lists the workbooks of an engagement by name or MIME type", async () => {
    vi.mocked(api).mockResolvedValueOnce({
      items: [
        { document_id: "1", file_name: "a.xlsx", mime_type: "application/octet-stream" },
        { document_id: "2", file_name: "b.XLSM", mime_type: "application/octet-stream" },
        { document_id: "3", file_name: "noext", mime_type: XLSX },
        { document_id: "4", file_name: "bill.pdf", mime_type: "application/pdf" },
      ],
    });
    expect((await listWorkbookDocuments("e1")).map((d) => d.document_id)).toEqual(["1", "2", "3"]);
  });
});
