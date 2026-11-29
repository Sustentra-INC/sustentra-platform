import type { ThreadFile } from "./threads";

/**
 * Files attached to request replies. The demo keeps them in the browser's IndexedDB so they
 * survive a refresh (localStorage is too small for files); "Reset demo" clears them. Live mode
 * keeps them in memory for the page only.
 * TODO(backend): upload reply attachments and serve them from the API, see W-12.
 */

const DB = "sustentra-demo-files";
const STORE = "files";
const memory = new Map<string, Blob>();

function open(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(DB, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

/** Keeps a file for this page, and in the browser too when `persist` (the demo). */
export async function keepFile(id: string, blob: Blob, persist: boolean): Promise<void> {
  memory.set(id, blob);
  if (!persist) return;
  const db = await open();
  if (!db) return;
  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).put(blob, id);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
  db.close();
}

async function readFile(id: string): Promise<Blob | null> {
  const kept = memory.get(id);
  if (kept) return kept;
  const db = await open();
  if (!db) return null;
  const blob = await new Promise<Blob | null>((resolve) => {
    try {
      const req = db.transaction(STORE, "readonly").objectStore(STORE).get(id);
      req.onsuccess = () => resolve((req.result as Blob | undefined) ?? null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  db.close();
  if (blob) memory.set(id, blob);
  return blob;
}

/** Saves a reply's file to the person's computer. False when the file is no longer here. */
export async function downloadFile(file: ThreadFile): Promise<boolean> {
  let href = file.url;
  let made: string | null = null;
  if (!href) {
    const blob = await readFile(file.id);
    if (!blob) return false;
    href = made = URL.createObjectURL(blob);
  }
  const a = document.createElement("a");
  a.href = href;
  a.download = file.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  if (made) window.setTimeout(() => URL.revokeObjectURL(made!), 1000);
  return true;
}

/** Forgets every demo file ("Reset demo"). */
export function clearDemoFiles(): Promise<void> {
  memory.clear();
  if (typeof indexedDB === "undefined") return Promise.resolve();
  return new Promise((resolve) => {
    try {
      const req = indexedDB.deleteDatabase(DB);
      req.onsuccess = req.onerror = req.onblocked = () => resolve();
    } catch {
      resolve();
    }
  });
}

/** A reply file's content: the seeded file from its address, an attached one from where it was kept. */
export async function fileBlob(file: ThreadFile): Promise<Blob | null> {
  if (!file.url) return readFile(file.id);
  try {
    const res = await fetch(file.url);
    return res.ok ? await res.blob() : null;
  } catch {
    return null;
  }
}

/** How many pages a PDF says it has, or null when that can't be read from it. */
export async function pdfPageCount(blob: Blob): Promise<number | null> {
  try {
    const text = new TextDecoder("latin1").decode(await blob.arrayBuffer());
    const pages = text.match(/\/Type\s*\/Page(?![a-zA-Z])/g)?.length ?? 0;
    return pages > 0 ? pages : null;
  } catch {
    return null;
  }
}
