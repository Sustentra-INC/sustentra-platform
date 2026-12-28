/**
 * The words of a PDF page and where they are, so a reviewer can select text on the page picture. The picture is the
 * server's (`/documents/{id}/pages/{n}/image`); only the text comes from the file, read here with pdf.js. Nothing is
 * drawn by pdf.js, and no script in the file can run.
 */
import type { PDFDocumentProxy } from "pdfjs-dist";

import { apiPath } from "../../../lib/api";

/** One run of text, as fractions of the page picture (0 to 1); `size` is its height. */
export interface PageWord {
  text: string;
  x: number;
  y: number;
  width: number;
  size: number;
}

/** pdf.js works in the page's own space (its crop box, turned by its rotation), as the server draws the picture. */
export function wordsOf(items: { str: string; width: number; transform: number[] }[], viewport: { width: number; height: number; transform: number[] }): PageWord[] {
  const [a, b, c, d, e, f] = viewport.transform;
  return items.flatMap((item) => {
    if (!item.str.trim()) return [];
    const [ia, ib, ic, id, x, y] = item.transform;
    const size = Math.hypot(a * ic + c * id, b * ic + d * id);
    const along = [a * ia + c * ib, b * ia + d * ib];
    // Text turned on its side is left to the box a reviewer can draw.
    if (!size || Math.abs(along[1]) > Math.abs(along[0]) * 0.1 || along[0] < 0) return [];
    const left = a * x + c * y + e;
    const baseline = b * x + d * y + f;
    return [{ text: item.str, x: left / viewport.width, y: (baseline - size * 0.8) / viewport.height, width: item.width / viewport.width, size: size / viewport.height }];
  });
}

let open: { documentId: string; pdf: Promise<PDFDocumentProxy> } | null = null;

async function openPdf(documentId: string): Promise<PDFDocumentProxy> {
  if (open?.documentId !== documentId) {
    void open?.pdf.then((pdf) => pdf.loadingTask.destroy()).catch(() => undefined);
    const pdf = import("pdfjs-dist").then((pdfjs) => {
      pdfjs.GlobalWorkerOptions.workerSrc ||= new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();
      return pdfjs.getDocument({ url: apiPath(`/documents/${encodeURIComponent(documentId)}/preview`), withCredentials: true, isEvalSupported: false, disableAutoFetch: true }).promise;
    });
    open = { documentId, pdf };
    pdf.catch(() => {
      if (open?.pdf === pdf) open = null; // asked for again next time
    });
  }
  return open.pdf;
}

/** The page's words; none for a scan, or when the file cannot be read here (its picture still shows, and a box can be drawn). */
export async function pageWords(documentId: string, page: number): Promise<PageWord[]> {
  try {
    const sheet = await (await openPdf(documentId)).getPage(page);
    const viewport = sheet.getViewport({ scale: 1 });
    const { items } = await sheet.getTextContent();
    return wordsOf(items.flatMap((i) => ("str" in i ? [i] : [])), viewport);
  } catch {
    return [];
  }
}
