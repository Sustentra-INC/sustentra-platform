"use client";

import { useEffect, useRef, useState } from "react";

import type { DraftRequest } from "../api/assistantAsk";
import { newIdempotencyKey } from "../api/requestThreads";
import { getRequestTree, requestTreeView, type RequestTreeResponse } from "../api/requestTree";
import { Dialog } from "../components/Dialog";
import { Dropdown } from "../components/Dropdown";
import { IconSend } from "../components/icons";
import { problemText } from "../requests/maybePromise";
import { folderChoices, REQUEST_TABS, rootKey, type RequestTab } from "../requests/requestTree";
import type { AskDraft, AttachedFiles } from "../requests/requestsStore";
import type { EngagementConfig } from "../types";
import { REQUEST_TYPES, type RequestType } from "../types/requests";
import { Attach } from "./MessageBox";
import { T } from "./text";

/** "New request": today's form and fields (from EvidenceRequests.tsx). The request arrives as a Draft under Review. */
export function NewRequestDialog({
  draft: made,
  engagement,
  onCancel,
  onAdd,
}: {
  /** Ask Sustentra's draft: the form opens filled with it. */
  draft?: DraftRequest;
  engagement: EngagementConfig;
  onCancel: () => void;
  onAdd: (draft: AskDraft, attached?: AttachedFiles) => Promise<unknown>;
}) {
  const [trees, setTrees] = useState<Partial<Record<RequestTab, RequestTreeResponse>>>({});
  const engagementId = engagement.engagementId;
  useEffect(() => {
    let live = true;
    for (const { tab } of REQUEST_TABS) {
      getRequestTree(engagementId, tab).then(
        (tree) => live && setTrees((cur) => ({ ...cur, [tab]: tree })),
        // Without the tree the server files it under the request's default category.
        () => undefined
      );
    }
    return () => {
      live = false;
    };
  }, [engagementId]);
  const { roots, index } = requestTreeView(trees);
  const madeTab = made?.category ? index.get(made.category)?.tab : undefined;
  const [pickedTab, setTab] = useState<RequestTab | null>(null);
  const tab = pickedTab ?? madeTab ?? "documents";
  const [picked, setCategory] = useState<string | null>(null);
  const category = picked ?? (made?.category && index.has(made.category) ? made.category : rootKey(roots, tab));
  const [whatIsNeeded, setWhatIsNeeded] = useState(made?.body ?? "");
  const [type, setType] = useState<RequestType>(made?.type ?? "clarify");
  const [files, setFiles] = useState<File[]>([]);
  // One Idempotency-Key per submit, reused when the same request with the same files is tried again.
  const submit = useRef<{ same: string; key: string } | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const me = (engagement.engagementTeam ?? []).find((m) => m.login === engagement.signedInLogin);
  const login = engagement.signedInLogin ?? "you";

  const add = () => {
    const text = whatIsNeeded.trim();
    if (pending || !text) return;
    const draft: AskDraft = {
      origin: "requests_tab",
      documentId: null,
      fieldKey: null,
      itemLabel: made?.title || text,
      facilityName: null,
      period: null,
      type,
      whatIsNeeded: text,
      raisedByName: me?.name ?? engagement.signedInName ?? login,
      raisedByLogin: login,
      category: category || null,
      ...(made?.client_contacts.length ? { clientContacts: made.client_contacts } : {}),
    };
    let attached: AttachedFiles | undefined;
    if (files.length) {
      const same = JSON.stringify([draft, files.map((f) => [f.name, f.size, f.lastModified])]);
      if (submit.current?.same !== same) submit.current = { same, key: newIdempotencyKey() };
      attached = { files, idempotencyKey: submit.current.key };
    }
    setPending(true);
    setProblem(null);
    onAdd(draft, attached).catch((error: unknown) => {
      setPending(false);
      // The server answered and refused (4xx): nothing was stored, so the next click is a new submit with a new key.
      const status = (error as { status?: unknown } | null)?.status;
      if (typeof status === "number" && status < 500) submit.current = null;
      setProblem(problemText(error));
    });
  };

  return (
    <Dialog
      size="md"
      closeDisabled={pending}
      icon={<IconSend size={18} />}
      title={T.newRequest}
      context={T.newDialog.context}
      onClose={() => !pending && onCancel()}
    >
      <form
        className="s1-req-add__form"
        onSubmit={(e) => {
          e.preventDefault();
          add();
        }}
      >
        <div className="s1-modal__field">
          <span id="newreq-area">{T.newDialog.area}</span>
          <Dropdown
            value={tab}
            onChange={(v) => {
              setTab(v as RequestTab);
              setCategory(rootKey(roots, v as RequestTab));
            }}
            options={REQUEST_TABS.map((t) => ({ value: t.tab, label: t.label }))}
            labelId="newreq-area"
          />
        </div>
        <div className="s1-modal__field">
          <span id="newreq-category">{T.newDialog.category}</span>
          <Dropdown
            value={category}
            onChange={setCategory}
            options={folderChoices(roots, index, tab).map((c) => ({ value: c.value, label: c.label }))}
            labelId="newreq-category"
            searchable
          />
        </div>
        <label className="s1-req-add__field">
          <span className="s1-field-label">{T.whatIsNeeded}</span>
          <textarea
            className="s1-textarea s1-req-add__need"
            rows={3}
            maxLength={2000}
            autoFocus
            placeholder={T.newDialog.placeholder}
            value={whatIsNeeded}
            onChange={(e) => setWhatIsNeeded(e.target.value)}
          />
        </label>
        <div className="s1-req-add__field">
          <span id="newreq-type" className="s1-field-label">
            {T.typeFilter}
          </span>
          <Dropdown value={type} onChange={(v) => setType(v as RequestType)} options={REQUEST_TYPES.map((t) => ({ value: t.value, label: t.label }))} labelId="newreq-type" />
        </div>
        <div className="s1-req-add__field">
          <span className="s1-field-label">
            {T.newDialog.attachment} <span className="s1-optional">{T.newDialog.optional}</span>
          </span>
          <Attach files={files} disabled={pending} onChange={setFiles} />
        </div>
        {problem ? (
          <p className="s1-system-banner" role="alert">
            {problem}
          </p>
        ) : null}
        <div className="s1-modal__actions">
          <button className="s1-button" type="button" disabled={pending} onClick={onCancel}>
            {T.cancel}
          </button>
          <button className="s1-button s1-button--pri" type="submit" disabled={!whatIsNeeded.trim() || pending}>
            {T.newDialog.add}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
