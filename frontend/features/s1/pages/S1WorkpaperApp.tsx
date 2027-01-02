"use client";

import type { MethodologyLogEntry } from "../utils/engagementActivity";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";

import {
  getSignedInUser,
  isSessionEnded,
  listWorkspaceEvidence,
  signInAgainPath,
  submitFieldReview,
  UploadInterruptedError,
  uploadDocumentWithProgress,
  setViewerRole,
  userFacingApiError,
} from "../api/s1Backend";
import { api, ApiError } from "../../../lib/api";
import { isActiveRun, readFailureMessage, requestRead, type ProcessingRunView } from "../api/processingRuns";
import { useProcessingRuns } from "../hooks/useProcessingRuns";
import { useTeamDirectory } from "../hooks/useTeamDirectory";
import { createDocumentBatch } from "../api/documentBatches";
import { demoBatchAiTypeDocument, registerDemoBatch } from "../demo-backend/batches";
import { BATCH_NOT_CREATED, useBatchProgress } from "../hooks/useBatchProgress";
import { readAfterUpload, withAutoRead, withReadingState } from "../utils/readingState";
import { useAutoRead } from "../hooks/useAutoRead";
import { reviewValuesFromFields, withRequestsFromAsks } from "../adapters/reviewValueAdapter";
import { withRecordPeriods } from "../utils/recordPeriods";
import {
  getRecalculation,
  getRecalculationReference,
  inScopeFieldsFrom,
  lookupEgridZip,
  type DataPointOption,
  type QualityCheck,
} from "../api/recalculation";
import {
  applyDocumentView,
  BACKEND_TYPE_IDS,
  decisionFromEdit,
  documentFacts,
} from "../utils/documentView";
import { ExtractionReview } from "../components/ExtractionReview";
import type { RereadState } from "../components/EvidenceTree";
import { EvidenceWorkspace, workspaceTarget, type WorkspaceProblem } from "../components/EvidenceWorkspace";
import { S1Chrome, type NavKey, type WorkpaperUser } from "../components/S1Chrome";
import { logout } from "../../auth/api";
import { navForView } from "../utils/navForView";
import type { DashboardTarget } from "../components/DashboardScreen";
import { UploadDialog, uploadTasksForItems, type SampleScript, type UploadTask } from "../components/UploadDialog";
import { expandUploads, type UploadItem } from "../utils/expandUploads";
import { ZipError } from "../utils/zipReader";
import { newUploadId, runUploadQueue } from "../utils/uploadRunner";
import type { UploadPick } from "../utils/uploadSources";
import { ASSURANCE_STANDARD_OPTIONS, SetupScreen } from "../components/SetupScreen";
import { DemoDocument } from "../components/demo/DemoDocument";
import {
  preparedInvoiceEvidence,
  preparedInvoiceValues,
  preparedInvoiceClassified,
  preparedInvoiceFoundOrder,
  DEMO_INVOICE_ID,
  DEMO_INVOICE_FILENAME,
} from "../fixtures/demo/preparedInvoice";
import { apiRequestThreads, apiRequestTree, EvidenceRequests } from "../components/EvidenceRequests";
import { DEMO_USER_ID, demoRepliesSnapshot, demoReplyFileUrl, demoThread, setDemoReplies } from "../demo-backend/requestThreads";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { BackendPageView } from "../components/BackendPageView";
import type { OpenedPlace } from "../utils/sourceAnchor";
import { DocumentContentView, OpenedSourceContext } from "../components/DocumentContentView";
import { SummaryDocumentReview, WithMethodologyFacts, type MethodologyFacts } from "../components/SummaryDocumentReview";
import { AddToRequestsModal } from "../components/AddToRequestsModal";
import { useToast } from "../components/Toast";
import { andThen } from "../requests/maybePromise";
import { DocumentPanel, DocumentReview, type LeaveGuard } from "../document-panel/DocumentPanel";
import { AFTER_LEAVING, LAST_CHANGE_LOST, SESSION_ENDED, answered, awaitingAnswer, noAnswerCame, refusedSignedOut, type AfterLeaving } from "../document-panel/afterLeaving";
import { TypedGuard } from "../document-panel/leave";
import { neighbourOf, type ListedDocument } from "../document-panel/order";
import { recordMessage } from "../document-panel/recordClient";
import { clearKeptEdits } from "../document-panel/useDocumentRecord";
import { linesOfDocuments, type DocumentLine } from "../document-panel/lines";
import type { AcceptedFacilities, SourceAt } from "../api/methodologyReview";
import { BackendOutputScreen } from "../components/BackendOutputScreen";
import { BackendDashboard } from "../components/BackendDashboard";
import { coverageRules } from "../fixtures/verification/coverageRules";
import { seedExaminations, verificationLines } from "../fixtures/verification/resultsDataset";
import { useVerificationStore } from "../verification/verificationStore";
import { useWorkpaperSync } from "../verification/useWorkpaperSync";
import { AI_TYPE } from "../constants/copy";
import { GlossaryPage } from "../components/GlossaryPage";
import { ReferenceGlossaryPage } from "../components/ReferenceGlossaryPage";
import { uploadProblemTitle } from "../constants/uploads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { inScopeFieldPlaceholders } from "../fixtures/scope/inScopeFields";
import type { EngagementConfig, FacilityOption, InScopeField, RecalculationSettings } from "../types";
import type { Ask } from "../types/requests";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { manufacturerValues } from "../fixtures/extraction/manufacturerValues";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { makeUploadItem, classifyGuess } from "../fixtures/upload/simulateUpload";
import { resetDemoDecisions } from "../demo-backend/calcTrace/decisions";
import { loadDemoState, saveDemoState, clearDemoState, loadSignedIn, saveSignedIn, type DemoSnapshot } from "../utils/demoPersistence";
import { DemoSignIn } from "../components/DemoSignIn";
import { SessionEndedPanel } from "../components/SessionEndedPanel";
import { EngagementPicker } from "../components/EngagementPicker";
import type { SetupSaveInfo } from "../components/SetupSaveStatus";
import {
  adoptSavedEntries,
  createEngagement,
  engagementFromBackend,
  facilitiesEdited,
  facilityListRev,
  getEngagement,
  setupSaveChangesNothing,
  setupSaveError,
  setupSavePayload,
  listEngagements,
  pickEngagement,
  rememberEngagement,
  boxOf,
  rebaseFacilities,
  saveEngagement,
  type BackendEngagement,
} from "../api/engagements";
import { useBackendRequestsStore } from "../requests/backendRequestsStore";
import { useRequestsStore, type AskDraft, type AttachedFiles } from "../requests/requestsStore";
import { createRequestWithFiles, requestActionMessage, requestBodyFromDraft, RequestActionError } from "../api/requests";
import type {
  ContainerState,
  DocumentDecision,
  NoteEntry,
  VehicleGroupSetting,
  EvidenceItem,
  ExtractedField,
  ReviewValue,
} from "../types";
import type { Citation, DraftRequest } from "../api/assistantAsk";
import { mergeStoredNotes } from "../api/workpaper";
import { addedValueMessage, deleteAddedValue, postAddedValue } from "../api/addedValues";
import { setAuditActor, type SessionAuditEntry } from "../utils/auditIntent";
import { useOpenEngagement } from "../utils/useOpenEngagement";
import { dashboardFigures, engagementActivity, firstValueToReview } from "../utils/engagementActivity";
import { SupportingSchedule } from "../components/SupportingSchedule";
import { withDemoGroupIds } from "../demo-backend/groupIds";
import {
  demoDecisions,
  demoDecisionsSnapshot,
  demoEngagement,
  setDemoAddedDocuments,
  setDemoDecisions,
  setDemoEngagement,
  setDemoValues,
} from "../demo-backend/state";
import { DEMO_ORG_ID } from "../demo-backend/engagement";
import { setDemoReviewView } from "../demo-backend/state";
import { acceptAllCode, postAcceptAll, previewAcceptAll } from "../api/acceptAll";
import { followInputs } from "../utils/facilityInputs";
import { adoptGroupIds } from "../utils/vehicleGroupIds";
import {
  createEvidenceFolder,
  createEvidenceLine,
  deleteEvidenceFolder,
  deleteEvidenceFuel,
  deleteEvidenceLine,
  renameEvidenceFuel,
  type FuelAnswer,
  getEvidenceActivity,
  getEvidenceTree,
  placementOfDocuments,
  summaryRecordsOfDocuments,
  isReferenceValue,
  requestRowsOf,
  type RequestRows,
  type EvidenceTab,
  moveEvidenceDocument,
  setDocumentFacility,
  setRereadState,
  renameEvidenceFolder,
  renameEvidenceLine,
  type CalculationLine,
  type EvidenceActivityItem,
  type EvidenceLineSetting,
  type FolderAnswer,
  type LineAnswer,
  type Placement,
  type RereadChoice,
  type TreeFolder,
} from "../api/evidenceTree";
import { serverValueTotals, type ValueTotals } from "../api/dashboard";
import { type WorkpaperView, useViewHistory, viewLabel } from "../utils/viewHistory";
import { REPLY_FILE_DOCUMENTS } from "../fixtures/requests/replyFileDocuments";
import type { ReplyFileFiled } from "../components/EvidenceRequests";
import type { RequestTab } from "../requests/requestTree";
import { SHOW_COVERAGE, SHOW_NEW_ACTIVITY_LOG, SHOW_NEW_GLOSSARY } from "../constants/features";
import { awaitingReviewCount } from "../api/requestTree";
import { demoRequestLayout, demoRequestTree, setDemoRequestLayout, setDemoRequests, type DemoRequestLayout } from "../demo-backend/requestsTree";
import type { RequestThreads } from "../requests/threads";
import { dismissArrivals, getArrivals, type ArrivalsResponse } from "../api/arrivals";
import { addComment, commentSummary, commentVersions, deleteComment, editComment, listComments, summaryKey } from "../api/comments";
import { demoCommentsSnapshot, setDemoComments } from "../demo-backend/comments";
import { getSignoffs, postSignoff, signoffCode, signoffKey, type SignoffState } from "../api/signoffs";
import { demoSignoffsSnapshot, setDemoSignoffs } from "../demo-backend/signoffs";
import { SignOffContext, type SignOffContextValue } from "../components/SignOff";
import { NotesContext, type NotesContextValue } from "../components/Notes";
import { clearDemoFiles } from "../requests/threadFiles";
import { resultsViewForLine, scheduleViewForLine } from "./lineLinks";
import { ContainerStateSurface } from "../components/ContainerStateSurface";
import { WorkspaceStateGate } from "../components/WorkspaceStateGate";
import { ActivityDrawer, type ActivityApi } from "../components/ActivityDrawer";
import { ActivityLogPage, type ActivityLogApi } from "../components/ActivityLogPage";
import { activityExportPath, activityLogExportPath, getActivity, getActivityLog, getEngagementMembers } from "../api/activity";
import { demoActivityCsv, setDemoActivitySources } from "../demo-backend/activity";
import { setDemoWorkspace } from "../demo-backend/workspaceReads";
import { useBackendCoverage } from "../components/useBackendCoverage";
import { testedExaminationKeys } from "../utils/verificationTable";
import { BackendMethodologyReview, SignerTeamContext } from "../components/BackendMethodologyReview";
import { AssignTaskProvider } from "../../tasks/AssignTaskContext";
import { emptyMethodologyReview } from "../fixtures/methodology/methodologyReview";
import type { MethodologyState } from "../types/methodology";

/** The files of the upload in progress (or just finished): the lines the Evidence banner lists,
 *  and the documents whose reads may still fail after the upload dialog has moved on. */
interface UploadBatch {
  /** One banner line per file not uploaded, by task id (a retry replaces its line). */
  notUploaded: Map<string, string>;
  notRead: string[];
  /** File name by document id, for the files that were stored. */
  names: Map<string, string>;
}


/** Why loading failed, in the API's words when it gave any. */
function loadFailure(error: unknown): string {
  return error instanceof Error ? error.message : "Check your connection and reload the page.";
}

/** A blank engagement — the starting point in backend mode. No templated data;
 *  the user configures it in Setup (or it is created/loaded from the backend). */
const EMPTY_ENGAGEMENT: EngagementConfig = {
  clientName: "",
  engagementId: "",
  reportingPeriod: { start: "", end: "" },
  facilities: [],
  regulation: "",
  conclusionType: "",
  assuranceLevel: "",
  boundaryApproach: "",
  scopeBoundaryStatement: "",
};

/** The demo's signed-in verifier, who writes the notes saved in fixture mode. */
/** Where a citation that is not a document leads. */
const CITATION_PAGE: Record<Citation["kind"], NavKey> = {
  document: "evidence",
  line: "evidence",
  request: "requests",
  category: "requests",
  calculation: "results",
  methodology: "methodology",
  engagement: "setup",
};

const DEMO_ACTOR = engagementConfig.engagementTeam?.find((m) => m.login === engagementConfig.signedInLogin)?.name;

/** Says what became of something a document sent, once it has left the screen. */
type Left = (what: AfterLeaving, why?: string) => void;

const NO_TEAM: NonNullable<EngagementConfig["engagementTeam"]> = [];

export function S1WorkpaperApp({ user }: { user?: WorkpaperUser } = {}) {
  const dataMode = process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture" ? "fixture" : "backend";
  // The demo site runs the same screens as staging; in fixture mode `lib/api.ts` answers their
  // requests from the in-browser demo backend (features/s1/demo-backend).
  const STAGING_SCREENS: boolean = dataMode === "backend" || dataMode === "fixture";
  // Demo-only: rehydrate the fixture state from localStorage once, so a refresh
  // does not wipe the walkthrough. Read a single time on mount.
  // The demo reads its own company's directory from the demo backend, as live reads the org's.
  const teamDirectory = useTeamDirectory(dataMode === "backend" ? user?.orgId : DEMO_ORG_ID, user?.role);
  const [persisted] = useState<DemoSnapshot | null>(() => (dataMode === "fixture" ? loadDemoState() : null));
  const [signedIn, setSignedIn] = useState<boolean>(() => (dataMode === "fixture" ? loadSignedIn() : true));
  // localStorage is read in initializers above; render nothing until mounted so
  // the server and first client render match (no hydration mismatch).
  // useSyncExternalStore returns false on the server / hydration pass and true
  // on the client, without a setState-in-effect.
  const mounted = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false
  );
  // Which rows of the Evidence tree are open (null: the default). Kept here so it survives a visit
  // to a document or a schedule.
  const [evidenceTreeOpen, setEvidenceTreeOpen] = useState<string[] | null>(null);
  const [evidenceFacility, setEvidenceFacility] = useState<string | null>(null);
  // The Dashboard's Blocking intake opens Supporting documents on the documents that can't be read.
  const [evidenceFilter, setEvidenceFilter] = useState<"blocked" | null>(null);
  // Which tab of the Evidence page is selected: kept here, like the open rows, so a visit to a document comes back to it.
  const [evidenceTab, setEvidenceTab] = useState<EvidenceTab>("supporting");
  // Where each document sits (Block 1, 2 or 3), from the Evidence tree; null until it has loaded.
  const [placements, setPlacements] = useState<ReturnType<typeof placementOfDocuments> | null>(null);
  // The calculation lines each document is on, from the same read of the tree.
  const [documentLines, setDocumentLines] = useState<Map<string, DocumentLine[]>>(() => new Map());
  const [summaryRecords, setSummaryRecords] = useState<ReturnType<typeof summaryRecordsOfDocuments> | null>(null);
  const [placementsError, setPlacementsError] = useState<string | null>(null);
  // The server's value counts from the same tree read, for the engagement they belong to (PRO-125).
  const [valueTotals, setValueTotals] = useState<{ id: string; totals: ValueTotals | null } | null>(null);
  const [placementsRetry, setPlacementsRetry] = useState(0);
  // Live: each document's value counts from the Supporting documents tree, for the W-08 rows and banner.
  // What the tree says about documents from requests (fromRequest, valuesToAccept, superseded rows: requests.md).
  const [requestRows, setRequestRows] = useState<RequestRows | null>(null);
  // The "arrived from requests" banner, as the server lists it (requests.md, arrivals).
  const [arrivals, setArrivals] = useState<ArrivalsResponse | null>(null);
  // Bumped after a save or replace from Requests, an accept, Accept all or a finished read: the tree and the
  // arrivals are read again (nothing is cleared here).
  const [arrivalsNudge, setArrivalsNudge] = useState(0);
  // Bumped after Accept all saves: the tree is read again.
  const [treeNudge, setTreeNudge] = useState(0);
  // PRO-125: the screen changes before a decision is saved, so the counts are read again once every save has
  // completed or failed, wherever the reviewer has gone by then.
  const savesPending = useRef(0);
  const countedSave = useCallback(async <T,>(save: Promise<T>): Promise<T> => {
    savesPending.current += 1;
    try {
      return await save;
    } finally {
      savesPending.current -= 1;
      if (savesPending.current === 0) setTreeNudge((n) => n + 1);
    }
  }, []);
  // What a document sent and is not answered yet (saves, Accepts, their Undo), wherever the reviewer is by then: a
  // session that ends meanwhile loses it.
  const unanswered = useRef(0);
  const sending = useCallback((call: Promise<unknown>) => {
    unanswered.current += 1;
    const answered = () => {
      unanswered.current -= 1;
    };
    call.then(answered, answered);
  }, []);
  // Documents whose Accept all met a busy server and is sent once more: said only when that fails too.
  const acceptAllAgain = useRef(new Set<string>());
  const [auditIntents, setAuditIntents] = useState<SessionAuditEntry[]>([]);
  const [demoState, setDemoState] = useState<ContainerState>(dataMode === "backend" ? "loading" : "populated");
  const [evidenceItems, setEvidenceItems] = useState<EvidenceItem[]>(
    dataMode === "backend" ? [] : persisted?.evidenceItems ?? manufacturerEvidence
  );
  // Extraction review data lifted to app state so accepts/corrections survive
  // navigation (fixture mode; backend mode fetches its own).
  const [reviewValues, setReviewValues] = useState<ReviewValue[]>(
    dataMode === "backend" ? [] : persisted?.reviewValues ?? manufacturerValues
  );
  // Changes when the server's from-request counts may have changed: a value decided (accept, correction, Accept all),
  // a save or replace from Requests, a read that finished. The tree and the arrivals are read again on it.
  const decisionsSignature = useMemo(() => reviewValues.map((v) => `${v.id}:${v.reviewState}`).join("|"), [reviewValues]);
  const arrivalsKey = `${arrivalsNudge}:${treeNudge}:${decisionsSignature}`;
  // The processing-runs poll's track(), for the read asked for after a save from Requests (set once it exists).
  const trackRead = useRef<((run: ProcessingRunView) => void) | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadTasks, setUploadTasks] = useState<UploadTask[]>([]);
  // The batch of the upload in progress (several files dropped together): its progress table.
  const [uploadBatchId, setUploadBatchId] = useState<string | null>(null);
  const [batchCreateFailed, setBatchCreateFailed] = useState(false);
  // Folders and zips (MVP-158): what was found in them, and what is being looked through now.
  const [uploadSummary, setUploadSummary] = useState<string[]>([]);
  const [unpackNote, setUnpackNote] = useState<string | null>(null);
  const uploadItems = useRef(new Map<string, UploadItem>());
  const uploadAbort = useRef<AbortController | null>(null);
  const uploadBatchRef = useRef<string | undefined>(undefined);
  const uploadRetryIds = useRef(new Set<string>());
  const uploadClientIds = useRef(new Map<string, string>());
  /** The engagement the upload in progress belongs to, fixed when it starts. */
  const uploadEngagementId = useRef<string>("");
  const activeEngagementId = useRef("");
  const unmounted = useRef(false);
  const uploadRunning = useRef(false);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  // Backend mode: every extracted field (facts about each document) and the reviewer's
  // saved decisions per document, laid over the machine's view of the evidence.
  const [workspaceFields, setWorkspaceFields] = useState<ExtractedField[]>([]);
  // Demo: the decisions saved with the demo's state come back on a reload (folders, moves), in the app and in the
  // demo backend, which answers the tree from them. Reset clears the saved state.
  const [documentDecisions, setDocumentDecisions] = useState<Record<string, DocumentDecision>>(() =>
    dataMode === "fixture" ? (persisted?.documentDecisions ?? {}) : {}
  );
  const demoDecisionsRead = useRef(false);
  if (dataMode === "fixture" && !demoDecisionsRead.current) {
    demoDecisionsRead.current = true;
    setDemoDecisions(persisted?.documentDecisions);
  }
  // Demo: the documents saved from Requests (W-07) reach the demo backend's Supporting documents
  // tree with their values as the app holds them. Set while rendering, before any screen asks for the tree.
  if (dataMode === "fixture") {
    const fromRequests = evidenceItems.filter((d) => d.fromRequestId);
    const ids = new Set(fromRequests.map((d) => d.documentId));
    setDemoAddedDocuments(fromRequests, reviewValues.filter((v) => ids.has(v.documentId)));
    // Every value as the app holds it: the tree's % accepted follows each Accept (W-13).
    setDemoValues(reviewValues);
  }
  const decisionsRef = useRef(documentDecisions);
  useEffect(() => {
    decisionsRef.current = documentDecisions;
  });
  const [gridRegions, setGridRegions] = useState<{ code: string; name: string }[] | undefined>(undefined);
  const [dataPoints, setDataPoints] = useState<DataPointOption[]>([]);
  // The fuels and vehicle types a vehicle group is chosen from (Setup, backend mode).
  const [backendError, setBackendError] = useState<WorkspaceProblem | null>(null);
  // Backend mode: a 401 from the API means the session ended (FE-007).
  const [sessionEnded, setSessionEnded] = useState(false);
  // What was typed when the session ended is not saved: the page that says so waits for the reader, then signs in here.
  const [endedUnsaved, setEndedUnsaved] = useState<{ signIn: string | null; what: keyof typeof SESSION_ENDED } | null>(null);
  const ended = useRef(false);
  // Edits a document could not save when it went away. Said on every screen, as the reviewer may be on any.
  // Each names its document, so it is said only in that document's engagement, and waits there.
  // One that names nothing (`engagementId: null`) is said at once, whatever is open.
  const [lostEdits, setLostEdits] = useState<(WorkspaceProblem & { engagementId: string | null })[]>([]);
  const addLostEdit = useCallback(
    (lost: WorkspaceProblem & { engagementId: string | null }) =>
      setLostEdits((cur) => [...cur.filter((l) => l.title !== lost.title || l.engagementId !== lost.engagementId), lost]),
    []
  );
  const sayLastChangeLost = useCallback((title: string = LAST_CHANGE_LOST) => addLostEdit({ title, message: "", engagementId: null }), [addLostEdit]);
  const verification = useVerificationStore(
    persisted?.examinations ?? (dataMode === "fixture" ? seedExaminations : {}),
    persisted?.findings ?? [],
    dataMode === "backend" ? user?.firstName ?? user?.email : DEMO_ACTOR,
    dataMode === "fixture"
  );
  const [sessionUploads, setSessionUploads] = useState<string[]>(persisted?.sessionUploads ?? []);
  // Engagement config is editable on Setup; facilities here feed the Workspace.
  // Backend mode starts blank (no templated data); fixture mode seeds the demo.
  // A demo saved before the engagement had a name gets the fixture's, so the context bar
  // shows the name rather than the ID.
  const [engagement, setEngagement] = useState<EngagementConfig>(
    persisted?.engagement
      ? { ...persisted.engagement, engagementName: persisted.engagement.engagementName || engagementConfig.engagementName }
      : dataMode === "fixture"
        ? engagementConfig
        : EMPTY_ENGAGEMENT
  );
  // Demo: the demo backend reads the engagement as the app holds it, a reload included (the
  // materiality from Engagement setup reaches Verification and Findings). Set while rendering.
  if (dataMode === "fixture") setDemoEngagement(engagement);
  // Backend mode: the org's engagements (S1-BE-002); null until loaded.
  const [engagements, setEngagements] = useState<BackendEngagement[] | null>(dataMode === "backend" ? null : []);

  // In-app screens are mirrored into browser history, scoped to the engagement (see
  // utils/viewHistory.ts), so Back and Forward step through them. `setActiveView` pushes an entry;
  // `goBack` returns to the screen the user came from, and `backLabel` names it.
  const history = useViewHistory(engagement.engagementId);
  const { view: activeView, previous: previousView } = history;
  // The open document's say before it goes away: what is typed and not saved is the reviewer's to keep or drop.
  const leaveGuard = useRef<LeaveGuard | null>(null);
  const setLeaveGuard = useCallback((guard: LeaveGuard | null) => {
    leaveGuard.current = guard;
  }, []);
  const leaving = useCallback((go: () => void) => {
    if (!leaveGuard.current) return go();
    void leaveGuard.current.ask().then((ok) => {
      if (ok) go();
    });
  }, []);
  const { navigate } = history;
  const setActiveView = useCallback<typeof navigate>((next) => leaving(() => navigate(next)), [leaving, navigate]);
  const goBack = history.back;
  // The document opens in a panel over the screen it was opened from, which stays as it was. A link or a reload has no
  // such screen: Supporting documents is under it.
  const shownView: WorkpaperView =
    activeView.name !== "extraction" ? activeView : previousView && previousView.name !== "extraction" && previousView.name !== "glossary" ? previousView : { name: "evidence" };
  // Where the screen under the panel goes back to: as it was before the panel opened over it.
  const [behind, setBehind] = useState<WorkpaperView | null>(null);
  if (activeView.name !== "extraction" && behind !== previousView) setBehind(previousView);
  const backLabel = behind ? viewLabel(behind) : "supporting documents";

  // Reference lists for Setup (backend mode): eGRID subregions for the facility picker and
  // the workbook's reported data points for the in-scope list.
  useEffect(() => {
    if (dataMode !== "backend") return;
    let live = true;
    getRecalculationReference()
      .then((ref) => {
        if (!live) return;
        setGridRegions(ref.egrid_subregions.map((r) => ({ code: r.egrid_subregion, name: r.name })));
        setDataPoints(ref.data_points ?? []);
      })
      .catch(() => undefined); // the picker simply stays hidden
    return () => {
      live = false;
    };
  }, [dataMode]);

  // Requests: the demo keeps them in the browser; with the backend every change goes to the server's
  // request actions and the screens show what it answers. Both hooks run (hooks cannot be skipped);
  // only the one for this mode is used.
  const fixtureRequests = useRequestsStore(dataMode === "backend" ? [] : persisted?.asks ?? seedAsks);
  const backendRequests = useBackendRequestsStore({
    engagementId: engagement.engagementId,
    onSessionEnded: handleSessionEnded,
  });
  const requests = dataMode === "backend" ? backendRequests : fixtureRequests;
  // Requests' user categories and moves are the server's (requests.md). The demo backend keeps them, and the demo saves
  // them with its state: read back once on start, copied here after every change.
  const [requestLayouts, setRequestLayouts] = useState<Record<string, DemoRequestLayout>>(
    () => (persisted?.requestLayouts as Record<string, DemoRequestLayout> | undefined) ?? {}
  );
  // The demo's request replies (the demo backend keeps them), saved with its state the same way.
  const [requestReplies, setRequestReplies] = useState<unknown>(() => persisted?.requestReplies ?? null);
  // The demo's internal notes (the demo backend keeps them, comments-and-signoff.md), saved with its state the same way.
  const [demoComments, setDemoCommentsCopy] = useState<unknown>(() => persisted?.comments ?? null);
  // The demo's sign-offs and change counters (the demo backend keeps them), saved with its state.
  const [demoSignoffs, setDemoSignoffsCopy] = useState<unknown>(() => persisted?.signoffs ?? null);
  const demoLayoutRead = useRef(false);
  if (dataMode === "fixture" && !demoLayoutRead.current) {
    demoLayoutRead.current = true;
    setDemoRequestLayout(requestLayouts[engagement.engagementId]);
    setDemoReplies(requestReplies);
    setDemoComments(demoComments);
    setDemoSignoffs(demoSignoffs);
  }
  // What the page keeps per request, per engagement. Replies, their files and where a file was placed are the server's
  // (since S-06/S-07), a New request's files are its opening message (DA-2) and notes on a request are Notes (comments
  // API). This holds only the page's own record of a reply file it just filed (the line under that file). The demo
  // saves it with its state.
  const [requestThreads, setRequestThreads] = useState<Record<string, RequestThreads>>(() => persisted?.requestThreads ?? {});
  const threadsHere = useMemo(() => requestThreads[engagement.engagementId] ?? {}, [requestThreads, engagement.engagementId]);
  // Internal notes (W-09) are the server's (comments API): the badge counts from one summary read per screen, read
  // again after any note change.
  const [noteCounts, setNoteCounts] = useState<ReadonlyMap<string, number>>(new Map());
  const [notesChanged, setNotesChanged] = useState(0);
  // A draft request Ask Sustentra made, waiting to open as a prefilled new-request form on Requests.
  const [requestDraft, setRequestDraft] = useState<DraftRequest | null>(null);
  // Reviewer sign-offs (W-10) are the server's (comments-and-signoff.md): every target's state from GET …/signoffs,
  // read when Methodology review or Verification opens and again after anything that can make one stale.
  const [signoffStates, setSignoffStates] = useState<ReadonlyMap<string, SignoffState>>(new Map());
  const [signoffsNudge, setSignoffsNudge] = useState(0);
  // The engagement whose sign-offs were read last, null after a read that failed.
  const [signoffsReadFor, setSignoffsReadFor] = useState<string | null>(null);
  const [signoffsArchived, setSignoffsArchived] = useState(false);
  const [signoffsForbidden, setSignoffsForbidden] = useState(false);
  // Demo: the demo backend lists the app's requests and threads on its Requests tree. Set while rendering.
  if (dataMode === "fixture") setDemoRequests(requests.asks, threadsHere);
  // The sidebar's Requests badge: "Awaiting your review" from the server's tree (its statusCounts, every sub-tab).
  const requestTreeApi = useMemo(
    () =>
      dataMode === "fixture"
        ? // The demo backend answers at once: Requests draws with its tree, never empty first.
          { ...apiRequestTree(engagement.engagementId), loadNow: (tab: RequestTab) => demoRequestTree(engagement.engagementId, tab) }
        : apiRequestTree(engagement.engagementId),
    [dataMode, engagement.engagementId]
  );
  // A request's thread: the server's routes; the demo backend answers them, at once, with its own copy of each file.
  const requestThreadApi = useMemo(
    () =>
      dataMode === "fixture"
        ? {
            ...apiRequestThreads(engagement.engagementId),
            fileUrl: (_ask: string, _reply: string, fileId: string) => demoReplyFileUrl(fileId),
            loadNow: (askId: string) => demoThread(engagement.engagementId, askId),
            // The demo reads a saved file at once (its values come with it).
            startRead: undefined,
          }
        : {
            ...apiRequestThreads(engagement.engagementId),
            // The read asked for after a save is followed like an upload's, so the banner learns when it is done.
            startRead: (documentId: string) =>
              requestRead(documentId).then((run) => {
                trackRead.current?.(run);
                return run;
              }),
          },
    [dataMode, engagement.engagementId]
  );
  const [awaitingReview, setAwaitingReview] = useState(0);
  // Bumped after a reply, a move or a category change saved on Requests: the badge reads the tree again.
  const [requestsChanged, setRequestsChanged] = useState(0);
  useEffect(() => {
    if (!engagement.engagementId) return;
    let live = true;
    const timer = window.setTimeout(() => {
      requestTreeApi
        .load("documents")
        .then((tree) => {
          if (live) setAwaitingReview(awaitingReviewCount(tree));
        })
        .catch(() => {
          // The badge waits for the next read; the Requests screen says if the tree can't be read.
        });
    }, 0);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [requestTreeApi, requests.asks, threadsHere, engagement.engagementId, requestsChanged]);

  // Findings and examination states are saved per engagement (backend mode). Requests are not:
  // the server's request actions keep them.
  const workpaper = useWorkpaperSync({
    enabled: dataMode === "backend",
    engagementId: engagement.engagementId,
    findings: verification.findings,
    examinations: verification.examinations,
    documents: documentDecisions,
    replaceAsks: requests.replaceAsks,
    replaceVerification: verification.replaceAll,
    replaceDocuments: setDocumentDecisions,
    // Who and when are the server's (R-1): what it stored is what the screens show.
    onSaved: (kind, id, stored) => {
      if (kind === "finding" || kind === "examination") verification.applyStored(kind, id, stored);
      else if (kind === "document") {
        // The screen changed before the save: the tree and the sign-offs are read again now the server has it.
        setTreeNudge((n) => n + 1);
        if (!Array.isArray(stored.notes)) return;
        const notes = stored.notes as NoteEntry[];
        setDocumentDecisions((cur) => {
          const held = cur[id];
          if (!held?.notes) return cur;
          return { ...cur, [id]: { ...held, notes: mergeStoredNotes(held.notes, notes) } };
        });
      }
    },
    onError: (error, engagementId) => {
      if (handleSessionEnded(error)) return;
      if (!stillOpen(engagementId)) sayLastChangeLost();
      else setBackendError({ title: LAST_CHANGE_LOST, message: userFacingApiError(error) });
    },
    onDropped: () => sayLastChangeLost(),
  });
  const [setupSave, setSetupSave] = useState<Omit<SetupSaveInfo, "onSaveNow">>({
    state: "idle",
    savedAt: null,
    problems: {},
    message: null,
  });
  /** Why an engagement's facility changes were not saved, by engagement: the answer can come after another one opened. It
   *  stays on show until a save carries new ones. */
  const [facilitiesNotSaved, setFacilitiesNotSaved] = useState<Record<string, string>>({});
  /** The last Setup save that failed, kept so Retry sends it again. */
  const failedSave = useRef<EngagementConfig | null>(null);
  /** Counts the engagements opened: a Setup save sent before its engagement was left is not that page's any more, even
   *  when the same engagement is open again. */
  const openings = useRef(0);
  /** The server's last answer for each engagement (GET or PATCH): a save sends its complete `settings` back. */
  const lastAnswer = useRef(new Map<string, BackendEngagement>());
  /** The server refused a Setup save with 403: this user can read Setup but not change it. */
  const [setupForbidden, setSetupForbidden] = useState(false);
  const setupReadOnly = dataMode === "backend" && (user?.role === "provider_admin" || setupForbidden);
  // A provider admin's 403 "Forbidden" reads as the sentence that says why (userFacingApiError).
  useEffect(() => {
    setViewerRole(dataMode === "backend" ? (user?.role ?? null) : null);
    return () => setViewerRole(null);
  }, [dataMode, user?.role]);
  // The engagement list's copies are the base of a save until Setup reads a fresh one.
  useEffect(() => {
    for (const row of engagements ?? []) if (!lastAnswer.current.has(row.id)) lastAnswer.current.set(row.id, row);
  }, [engagements]);
  // An upload never carries on into another engagement or after the app is left: a change of
  // engagement (or leaving) stops it, and what it was showing is cleared.
  useEffect(() => {
    const previous = activeEngagementId.current;
    activeEngagementId.current = engagement.engagementId;
    if (previous !== engagement.engagementId && uploadRunning.current) {
      uploadAbort.current?.abort();
      uploadRunning.current = false;
      setIsUploading(false);
      setUnpackNote(null);
      setUploadTasks([]);
      setUploadSummary([]);
      setUploadNotice(null);
    }
  }, [engagement.engagementId]);
  useEffect(() => {
    unmounted.current = false;
    return () => {
      unmounted.current = true;
      uploadAbort.current?.abort();
    };
  }, []);
  // Closing the tab or reloading mid-upload asks first: files not yet sent would be lost.
  useEffect(() => {
    if (!isUploading) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [isUploading]);
  const saveTimer = useRef<number | null>(null);
  const [inScopeFields, setInScopeFields] = useState<InScopeField[]>(
    persisted?.inScopeFields ?? (dataMode === "fixture" ? inScopeFieldPlaceholders : [])
  );
  // Methodology review (demo): the verifier's acceptances and changes to the stated methodology.
  const [methodology] = useState<MethodologyState>(() => persisted?.methodology ?? emptyMethodologyReview());
  // Backend mode: the methodology decisions' history, for the activity log.
  const [methodologyActivity, setMethodologyActivity] = useState<MethodologyLogEntry[]>([]);

  // Demo-only: snapshot fixture state to localStorage so a refresh keeps it.
  useEffect(() => {
    if (dataMode !== "fixture") return;
    saveDemoState({
      engagement,
      evidenceItems,
      reviewValues,
      inScopeFields,
      sessionUploads,
      asks: requests.asks,
      examinations: verification.examinations,
      findings: verification.findings,
      methodology,
      requestLayouts,
      requestReplies,
      requestThreads,
      comments: demoComments,
      signoffs: demoSignoffs,
      // The demo backend's copy: every folder, move and placement it saved, including ones the app only reads back.
      documentDecisions: { ...documentDecisions, ...demoDecisionsSnapshot() },
    });
  }, [
    dataMode,
    engagement,
    evidenceItems,
    reviewValues,
    inScopeFields,
    sessionUploads,
    requests.asks,
    verification.examinations,
    verification.findings,
    methodology,
    requestLayouts,
    requestReplies,
    requestThreads,
    demoComments,
    demoSignoffs,
    documentDecisions,
  ]);


  function resetDemo() {
    clearDemoState();
    resetDemoDecisions();
    // Files attached to request replies live in the browser too; reload once they are gone.
    void clearDemoFiles().finally(() => {
      if (typeof window !== "undefined") window.location.reload();
    });
  }

  // The scripted "upload one invoice" beat: add the prepared doc + values, play
  // the analysis progress, then open Extraction Review with the highlight.
  const [sampleScript, setSampleScript] = useState<SampleScript | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);
  const [evidenceEvents, setEvidenceEvents] = useState<EvidenceActivityItem[]>([]);
  // Entries kept only in this session carry the signed-in person's name, never a placeholder person.
  useEffect(() => {
    const login = engagement.signedInLogin ?? (dataMode === "backend" ? user?.email : undefined) ?? "";
    const name = engagement.signedInName ?? (dataMode === "backend" ? user?.firstName ?? user?.email : DEMO_ACTOR) ?? "";
    setAuditActor({ id: login, name });
  }, [engagement.signedInLogin, engagement.signedInName, user, dataMode]);
  // The engagement that is open now, for answers that arrive after the user switched (they are dropped).
  const stillOpen = useOpenEngagement(engagement.engagementId);
  const keepMethodologyActivity = useCallback(
    (entries: MethodologyLogEntry[]) => {
      if (stillOpen(engagement.engagementId)) setMethodologyActivity(entries);
    },
    [stillOpen, engagement.engagementId]
  );

  function runSampleUpload() {
    if (evidenceItems.some((i) => i.documentId === DEMO_INVOICE_ID)) {
      setUploadOpen(false);
      setActiveView({ name: "extraction", documentId: DEMO_INVOICE_ID });
      return;
    }
    const now = new Date().toISOString();
    setEvidenceItems((cur) => [preparedInvoiceEvidence(now), ...cur]);
    setReviewValues((cur) => [...preparedInvoiceValues, ...cur]);
    setSessionUploads((cur) => [DEMO_INVOICE_ID, ...cur]);
    setSampleScript({ filename: DEMO_INVOICE_FILENAME, stage: "uploading", found: [], progress: 0.1 });

    const patchDoc = (patch: Partial<EvidenceItem>) =>
      setEvidenceItems((cur) => cur.map((i) => (i.documentId === DEMO_INVOICE_ID ? { ...i, ...patch } : i)));
    const step = (ms: number, fn: () => void) => window.setTimeout(fn, ms);

    step(500, () => setSampleScript((s) => (s ? { ...s, stage: "analyzing", progress: 0.35 } : s)));
    step(1300, () => {
      patchDoc({ processingState: "ingested", detectedType: "Electricity bill" });
      setSampleScript((s) => (s ? { ...s, stage: "classified", classified: "Electricity bill · Kent Cannery", progress: 0.55 } : s));
    });
    step(1800, () => setSampleScript((s) => (s ? { ...s, found: preparedInvoiceFoundOrder.slice(0, 1), progress: 0.7 } : s)));
    step(2200, () => setSampleScript((s) => (s ? { ...s, found: preparedInvoiceFoundOrder.slice(0, 2), progress: 0.82 } : s)));
    step(2600, () => setSampleScript((s) => (s ? { ...s, found: preparedInvoiceFoundOrder.slice(0, 3), progress: 0.92 } : s)));
    step(3100, () => {
      patchDoc(preparedInvoiceClassified);
      setSampleScript((s) => (s ? { ...s, stage: "done", progress: 1 } : s));
    });
    step(3600, () => {
      setSampleScript(null);
      setUploadOpen(false);
      setActiveView({ name: "extraction", documentId: DEMO_INVOICE_ID });
    });
  }

  /** On a 401, send the user to log in again (back to this page afterwards).
   *  Returns true when the error was handled that way. */
  function handleSessionEnded(error: unknown): boolean {
    if (!isSessionEnded(error)) return false;
    if (ended.current) {
      // The save it was waiting for has its answer now.
      if (refusedSignedOut(error)) setEndedUnsaved((cur) => cur && { ...cur, what: "notSaved" });
      return true;
    }
    ended.current = true;
    const path = signInAgainPath(window.location.pathname + window.location.search);
    // Something typed goes with the session: the page says so, and nothing of the client's stays behind.
    // Something sent has no answer yet: it may have been saved.
    const sent = awaitingAnswer();
    const unsaved = unanswered.current > 0 || (leaveGuard.current?.unsaved() ?? false);
    clearKeptEdits();
    if (sent || unsaved) setEndedUnsaved({ signIn: path, what: sent ? "unsure" : "notSaved" });
    setSessionEnded(true);
    if (path && !sent && !unsaved) window.location.assign(path);
    return true;
  }

  /** Makes a call from a document's review. When it fails and that review has gone from the screen, the app says so,
   *  naming the document; the error is thrown all the same. `again`: it is about to be sent once more. */
  function saveSaid<T>(save: () => Promise<T>, from: { isOpen: () => boolean; left: Left; again?: (error: unknown) => boolean }): Promise<T> {
    const call = (async () => {
      try {
        return await answered(save());
      } catch (error) {
        if (!from.again?.(error) && !handleSessionEnded(error) && !from.isOpen()) {
          if (noAnswerCame(error)) from.left("unsure");
          else from.left("notSaved", recordMessage(error));
        }
        throw error;
      }
    })();
    sending(call);
    return call;
  }

  /** Saves a decision on one value; a failure is thrown in words for the card, unless the session ended. */
  async function saveDecision(review: Parameters<typeof submitFieldReview>[0], from: Parameters<typeof saveSaid>[1]): Promise<void> {
    try {
      await saveSaid(() => countedSave(submitFieldReview(review)), from);
    } catch (error) {
      if (handleSessionEnded(error)) return;
      throw error instanceof ApiError ? new Error(userFacingApiError(error)) : error;
    }
  }

  useEffect(() => {
    if (dataMode !== "backend") return;
    // Confirm the session first, so a signed-out visitor is sent to log in even
    // before an engagement is configured; then load the workspace.
    void getSignedInUser()
      .then(() => listEngagements())
      .then((items) => {
        setEngagements(items);
        if (!stillOpen("")) return; // one was opened from the list meanwhile
        const picked =
          items.find((item) => item.id === history.requestedEngagement) ?? pickEngagement(items);
        if (picked) {
          stillOpen.markOpen(picked.id);
          setEngagement(engagementFromBackend(picked));
          rememberEngagement(picked.id);
        }
        return refreshBackendWorkspace(undefined, picked?.id ?? "");
      })
      .catch((error: unknown) => {
        if (handleSessionEnded(error)) return;
        setBackendError({ title: "Couldn't load the engagement", message: loadFailure(error) });
        setDemoState("error_degraded");
      });
  }, [dataMode]);

  async function refreshBackendWorkspace(
    nextContainerState?: ContainerState,
    engagementId: string = engagement.engagementId
  ) {
    if (!stillOpen(engagementId)) return; // asked for by something of an engagement since left
    // No engagement configured yet → nothing to fetch; show the empty state.
    if (!engagementId) {
      setEvidenceItems([]);
      setWorkspaceFields([]);
      setReviewValues([]);
      setDemoState("empty_nothing_yet");
      return;
    }
    setBackendError(null);
    setAutoReadNudge((n) => n + 1);
    try {
      const workspace = await listWorkspaceEvidence(engagementId);
      if (!stillOpen(engagementId)) return;
      setEvidenceItems(workspace.evidence);
      setWorkspaceFields(workspace.fields);
      setReviewValues(reviewValuesFromFields(workspace.fields, workspace.evidence));
      setDemoState(nextContainerState ?? (workspace.evidence.length === 0 ? "empty_nothing_yet" : "populated"));
    } catch (error) {
      if (handleSessionEnded(error) || !stillOpen(engagementId)) return;
      setBackendError({ title: "Couldn't load the evidence", message: loadFailure(error) });
      setDemoState("error_degraded");
    }
  }

  // Backend mode: reads run in the background. The runs say which documents are still being
  // read, and the page hears when a read finishes. Fixture mode never fetches or schedules.
  const uploadBatch = useRef<UploadBatch>({ notUploaded: new Map(), notRead: [], names: new Map() });
  // Reads a reviewer asked for (setting a document's type), by run id, with the banner title to
  // use if one fails after the request has answered.
  const rereadRuns = useRef(new Map<string, string>());
  // Re-reads a move onto a line of another type asked for, by document id (shown on the document's row).
  const [rereads, setRereads] = useState<Record<string, RereadState>>({});
  const [autoReadNudge, setAutoReadNudge] = useState(0); // bumped when documents change, so the automatic read's status is looked at
  const movedRereads = useRef(new Set<string>()); // documents whose read a move asked for, until it is reported


  /** The Evidence banner for an upload batch: the files that weren't uploaded or weren't read.
   *  `refreshBackendWorkspace` clears the banner as it starts, so this is set after a refresh. */
  function showUploadProblems(batch: UploadBatch) {
    const notUploaded = Array.from(batch.notUploaded.values());
    if (notUploaded.length === 0 && batch.notRead.length === 0) return;
    const lines = [...notUploaded, ...batch.notRead];
    const shown = lines.slice(0, 5);
    setBackendError({
      title: uploadProblemTitle(notUploaded.length, batch.notRead.length),
      message:
        shown.join(" ") + (lines.length > shown.length ? ` And ${lines.length - shown.length} more are listed in the upload pop-up.` : ""),
    });
  }

  /** Reads that were queued have finished: settle the upload dialog's rows, load what the reads
   *  produced once, then tell what failed. */
  function handleReadsFinished(runs: ProcessingRunView[]) {
    setAutoReadNudge((n) => n + 1); // a summary document that just finished reading starts the automatic read
    setArrivalsNudge((n) => n + 1); // a document from a request that was being read now has values to accept
    const batch = uploadBatch.current;
    let problem: WorkspaceProblem | null = null;
    for (const run of runs) {
      const rereadTitle = rereadRuns.current.get(run.run_id);
      if (rereadTitle !== undefined) {
        rereadRuns.current.delete(run.run_id);
        if (run.status === "failed") problem = { title: rereadTitle, message: readFailureMessage(run) };
        if (movedRereads.current.has(run.document_id) && dataMode === "backend") {
          const finished = run.status === "failed" ? "failed" : "done";
          void setRereadState(engagement.engagementId, run.document_id, finished, finished === "failed" ? readFailureMessage(run) : undefined).catch(() => undefined);
          movedRereads.current.delete(run.document_id);
        }
        setRereads((cur) => {
          const shown = cur[run.document_id];
          if (!shown) return cur;
          if (run.status === "failed") return { ...cur, [run.document_id]: { ...shown, status: "failed", message: readFailureMessage(run) } };
          const { [run.document_id]: _done, ...rest } = cur;
          void _done;
          return rest;
        });
        continue;
      }
      const name = batch.names.get(run.document_id);
      if (name === undefined) continue;
      const patch: Partial<UploadTask> =
        run.status === "completed"
          ? { stage: "done" }
          : { stage: "failed", error: `Uploaded, but could not be read: ${readFailureMessage(run)}` };
      setUploadTasks((current) =>
        current.map((task) => (task.documentId === run.document_id ? { ...task, ...patch } : task))
      );
      if (patch.stage === "failed") batch.notRead.push(`${name}: ${patch.error}`);
    }
    void refreshBackendWorkspace("populated").then(() => {
      if (!stillOpen(engagement.engagementId)) return;
      if (problem) setBackendError(problem);
      else showUploadProblems(batch);
    });
  }

  const reads = useProcessingRuns({
    enabled: dataMode === "backend",
    engagementId: engagement.engagementId,
    onFinished: handleReadsFinished,
    onError: handleSessionEnded,
  });
  trackRead.current = reads.track;

  // Sustentra's AI reads a summary document by itself after its upload: its rows say "Reading…" meanwhile.
  const autoRead = useAutoRead({ enabled: dataMode === "backend", engagementId: engagement.engagementId, nudge: autoReadNudge });

  const batchProgress = useBatchProgress({
    enabled: dataMode === "backend" || dataMode === "fixture",
    engagementId: engagement.engagementId,
    batchId: uploadBatchId,
    uploading: isUploading,
    onError: handleSessionEnded,
  });

  function selectEngagement(id: string) {
    const row = engagements?.find((item) => item.id === id);
    if (!row || stillOpen(row.id)) return; // the open one picked again: it stays as it is
    stillOpen.markOpen(row.id); // answers for the engagement just left are stale from this moment
    leaveEngagement();
    setEngagement(engagementFromBackend(row));
    rememberEngagement(row.id);
    clearLeftEngagement("loading");
    void refreshBackendWorkspace(undefined, row.id);
  }

  /** Another engagement opens (or none): nothing of the one just left may show, whether the new one's answers come,
   *  are slow or fail. Its findings, examinations, document decisions and requests are `useWorkpaperSync`'s to clear,
   *  because it also keeps what was not saved. What is held per engagement or per document stays. */
  function clearLeftEngagement(next: ContainerState) {
    openings.current += 1;
    setEvidenceItems([]);
    setWorkspaceFields([]);
    setReviewValues([]);
    setDemoState(next);
    setBackendError(null);
    setEvidenceEvents([]);
    setEvidenceFacility(null);
    setEvidenceFilter(null);
    setEvidenceTab("supporting");
    setEvidenceTreeOpen(null);
    setPlacements(null);
    setPlacementsError(null);
    setDocumentLines(new Map());
    setSummaryRecords(null);
    setValueTotals(null);
    setRequestRows(null);
    setArrivals(null);
    setQualityChecks(undefined);
    setOfferedFacilities(undefined);
    setDocumentOrders({});
    setNoteCounts(new Map());
    setSignoffStates(new Map());
    setSignoffsReadFor(null);
    setSignoffsArchived(false);
    setAwaitingReview(0);
    setMethodologyActivity([]);
    setRequestDraft(null);
    setRequestFor(null);
    setSetupSave({ state: "idle", savedAt: null, problems: {}, message: null });
    failedSave.current = null;
    setUploadTasks([]);
    setUploadSummary([]);
    setUploadNotice(null);
    setUploadBatchId(null);
    setBatchCreateFailed(false);
  }

  async function createAndSelectEngagement(name: string) {
    try {
      const row = await createEngagement(name);
      setEngagements((current) => [row, ...(current ?? [])]);
      stillOpen.markOpen(row.id);
      leaveEngagement();
      setEngagement(engagementFromBackend(row));
      rememberEngagement(row.id);
      clearLeftEngagement("loading");
      await refreshBackendWorkspace(undefined, row.id);
    } catch (error) {
      if (handleSessionEnded(error)) return;
      throw new Error(
        error instanceof ApiError && error.status === 403
          ? "Your role can view engagements but not create them."
          : userFacingApiError(error)
      );
    }
  }

  /** The save line of the open engagement. */
  function saveInfo(): SetupSaveInfo | undefined {
    if (!engagement.engagementId) return undefined;
    const reason = facilitiesNotSaved[engagement.engagementId];
    return { ...setupSave, onSaveNow: saveSetupNow, ...(reason ? { problems: { ...setupSave.problems, facilities: reason }, canRetry: setupSave.state === "error" && setupSave.canRetry !== false } : {}) };
  }

  // Setup edits save to the picked engagement shortly after typing stops.
  const pendingSave = useRef<EngagementConfig | null>(null);

  function flushEngagementSave() {
    if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
    saveTimer.current = null;
    const config = pendingSave.current;
    if (!config || runningSaves.current.has(config.engagementId)) return; // sent when the save on its way is done
    pendingSave.current = null;
    void persistEngagement(config);
  }

  /** Sends what is waiting before another engagement opens; what must wait for a save on its way goes after it. */
  function leaveEngagement() {
    flushEngagementSave();
    if (pendingSave.current) leftSaves.current.set(pendingSave.current.engagementId, pendingSave.current);
    pendingSave.current = null;
  }

  // Setup saves on their way to the server.
  const savesInFlight = useRef(0);

  /** When the server last saved this engagement (its `updated_at`), or null if it has not answered yet. */
  function serverSavedAt(engagementId: string): Date | null {
    const at = new Date(lastAnswer.current.get(engagementId)?.updated_at ?? "");
    return Number.isNaN(at.getTime()) ? null : at;
  }

  /** "Save changes" and Retry: saves what is waiting, or what last failed. With neither, a save still on its way is
   *  left to finish, and otherwise the page keeps the time of its last real save: it never says Saved without one. */
  function saveSetupNow() {
    const waiting = pendingSave.current ?? failedSave.current;
    if (waiting) {
      pendingSave.current = waiting;
      flushEngagementSave();
      return;
    }
    if (savesInFlight.current > 0) return;
    setSetupSave((current) => (current.savedAt ? { ...current, state: "saved", message: null } : current));
  }

  /** The save on its way for each engagement. One at a time: the next is made from this one's answer, so the server never
   *  takes this page's own save for someone else's change (PRO-121). */
  const runningSaves = useRef(new Map<string, Promise<unknown>>());
  /** What was still waiting for such a save when its engagement was left. */
  const leftSaves = useRef(new Map<string, EngagementConfig>());

  function runSave<T>(engagementId: string, send: () => Promise<T>): Promise<T> {
    const save = send().finally(() => {
      runningSaves.current.delete(engagementId);
      const left = leftSaves.current.get(engagementId);
      leftSaves.current.delete(engagementId);
      if (left) void persistEngagement(left, true);
      else if (pendingSave.current?.engagementId === engagementId && saveTimer.current === null) flushEngagementSave();
    });
    runningSaves.current.set(engagementId, save);
    return save;
  }

  /** `afterLeaving`: what was still waiting when its engagement was left. */
  function persistEngagement(config: EngagementConfig, afterLeaving = false): Promise<void> {
    return runSave(config.engagementId, () => sendEngagement(config, afterLeaving));
  }

  async function savesDone() {
    while (runningSaves.current.size) await Promise.allSettled([...runningSaves.current.values()]);
  }

  async function sendEngagement(config: EngagementConfig, afterLeaving: boolean) {
    // Each section saves on its own: one that cannot be saved yet keeps its last saved value in this save, and the
    // rest go through.
    const { payload, problems } = setupSavePayload(config, savedConfigOf(config.engagementId));
    // Nothing differs from the server's last answer: no request (it would only log a Setup change that changed nothing).
    const last = lastAnswer.current.get(config.engagementId);
    const carriesFacilities = facilitiesEdited(payload, last?.settings ?? {});
    // The save line is the page's this save was made on. Once that was left, nothing is said on it and a failure is
    // said at once instead. What was typed is not brought back: Retry would send the whole old page over what a
    // colleague changed since.
    const opening = afterLeaving || !stillOpen(config.engagementId) ? null : openings.current;
    const onItsPage = () => opening === openings.current && stillOpen(config.engagementId);
    const say = (next: Parameters<typeof setSetupSave>[0], failed: EngagementConfig | null) => {
      if (!onItsPage()) return;
      failedSave.current = failed;
      setSetupSave(next);
    };
    const sayFailed = (save: Omit<SetupSaveInfo, "onSaveNow">, retry: boolean) => {
      // A newer one of the same page still waits: it carries this one's changes too.
      if (!onItsPage() && !leftSaves.current.has(config.engagementId)) sayLastChangeLost();
      say(save, retry ? config : null);
    };
    if (last && setupSaveChangesNothing(payload, last)) {
      say((current) => ({ ...current, state: current.savedAt ? "saved" : "idle", problems, message: null, error: null }), null);
      return;
    }
    say((current) => ({ ...current, state: "saving", problems, message: null, error: null }), failedSave.current);
    if (carriesFacilities) sayFacilitiesNotSaved(config.engagementId, null);
    savesInFlight.current += 1;
    try {
      const answer = await saveEngagement(payload, last);
      if (onItsPage()) failedSave.current = null;
      // The facility list changed meanwhile: the page takes it, and says this page's changes were not saved.
      const facilities = takeAnswer(answer, config, carriesFacilities);
      const row = lastAnswer.current.get(answer.id) ?? answer;
      adoptSavedGroups(row);
      // The page becomes the server's answer. While newer edits wait (or a section was held back), only what the
      // server gave the saved entries (ids, initials) is taken, so nothing typed since is lost.
      if (stillOpen(row.id)) {
        const settled = !pendingSave.current && Object.keys(problems).length === 0;
        // Opened again meanwhile, the page still shows what the server had before this save.
        setEngagement((current) => (settled && (!onItsPage() || current === config || current === facilities.page) ? withAnswer(current, row) : adoptSavedEntries(current, row)));
        if (pendingSave.current) pendingSave.current = adoptSavedEntries(pendingSave.current, row);
      }
      const left = leftSaves.current.get(row.id);
      if (left) leftSaves.current.set(row.id, adoptSavedEntries(left, row));
      // Saved at the server's time for this save. An engagement has one save on its way at a time; another one's is not said here.
      if (stillOpen(row.id)) setSetupSave({ state: "saved", savedAt: serverSavedAt(row.id) ?? new Date(), problems, message: null });
      if (facilities.notSaved) sayFacilitiesNotSaved(row.id, facilities.notSaved);
    } catch (error) {
      if (handleSessionEnded(error)) return;
      if (error instanceof ApiError && error.status === 404) {
        engagementGone(config.engagementId);
        return;
      }
      // 422: the user's text stays and the message shows where it applies. Sending the same again would be refused
      // again, so there is no Retry: the next edit saves.
      const refused = setupSaveError(error);
      if (refused) {
        const section = refused.place === "contacts" || refused.place === "team" ? refused.place : null;
        sayFailed(
          {
            state: "error",
            savedAt: null,
            problems: section ? { [section]: refused.message } : {},
            message: refused.message,
            error: refused,
            canRetry: false,
          },
          false
        );
        return;
      }
      if (error instanceof ApiError && error.status === 403) setSetupForbidden(true);
      sayFailed(
        {
          state: "error",
          savedAt: null,
          problems: {},
          message:
            error instanceof ApiError && error.status === 403
              ? "Your role can view this engagement but not change it."
              : userFacingApiError(error),
        },
        true
      );
    } finally {
      savesInFlight.current -= 1;
    }
  }

  function sayFacilitiesNotSaved(engagementId: string, reason: string | null) {
    setFacilitiesNotSaved(({ [engagementId]: _before, ...others }) => (reason ? { ...others, [engagementId]: reason } : others));
  }

  /** Sends what is waiting to be saved and waits for every save on its way. False when the facilities on the page are
   *  still not the ones the server has (a save failed). */
  async function settleSaves(): Promise<boolean> {
    const page = pendingSave.current ?? engagement;
    if (pendingSave.current ?? failedSave.current) saveSetupNow();
    await savesDone();
    const row = lastAnswer.current.get(page.engagementId);
    return !row || !facilitiesEdited(page, row.settings);
  }

  /** The facility list an Accept put in place, on the page and in any save still waiting: without it, that save would
   *  carry the list from before the Accept. */
  function takeAcceptedList(engagementId: string, done: AcceptedFacilities) {
    if (!stillOpen(engagementId) || !done.facilities) return;
    const take = (config: EngagementConfig): EngagementConfig => ({
      ...config, facilities: done.facilities!, facilityList: done.facilityList, facilityDraft: undefined,
      ...(done.recalculation ? { recalculation: done.recalculation } : {}),
    });
    setEngagement(take);
    if (pendingSave.current) pendingSave.current = take(pendingSave.current);
    if (failedSave.current) failedSave.current = take(failedSave.current);
    const row = lastAnswer.current.get(engagementId);
    if (row) {
      lastAnswer.current.set(engagementId, {
        ...row,
        settings: { ...row.settings, facilities: done.facilities, facilityList: done.facilityList, facilityDraft: undefined, ...(done.recalculation ? { recalculation: done.recalculation } : {}) },
        facilities_rev: done.rev,
        updated_at: done.updatedAt ?? row.updated_at,
      });
    }
  }

  /** The engagement as the server last had it, or null if it is not known yet. */
  function savedConfigOf(engagementId: string): EngagementConfig | null {
    const row = lastAnswer.current.get(engagementId);
    return row ? engagementFromBackend(row) : null;
  }

  /** Keeps the server's answer (the base of the next save) and, live, the engagement list's copy. The facility list on
   *  the page, and in a save still waiting, follows it: only what this page changed stays, and only when nobody else
   *  changed the list. `sent` is the copy a save sent and `carried` whether it had facility changes; `page` is that copy
   *  as it now stands; `notSaved` says that facility changes of this page were not taken. */
  function takeAnswer(answer: BackendEngagement, sent?: EngagementConfig, carried = false): { page?: EngagementConfig; notSaved: string | null } {
    const last = lastAnswer.current.get(answer.id);
    // An answer that arrives after a later one is not the newest: the later one stays.
    const row = last && answer.updated_at < last.updated_at ? last : answer;
    lastAnswer.current.set(row.id, row);
    const taken = carried && !answer.facilities_not_saved;
    const keep = !answer.facilities_not_saved && (taken || facilityListRev(row) === facilityListRev(last));
    const before = taken && sent ? sent : boxOf(last?.settings ?? {});
    let lost = false;
    const rebase = (config: EngagementConfig) => {
      if (!last || config.engagementId !== row.id) return { config, lost: false };
      const next = rebaseFacilities(config, before, row.settings, keep);
      return { ...next, config: followInputs(next.config, last.settings, row.settings) };
    };
    for (const waiting of [pendingSave, failedSave]) {
      if (!waiting.current) continue;
      const next = rebase(waiting.current);
      lost ||= next.lost;
      waiting.current = next.config;
    }
    const left = leftSaves.current.get(row.id);
    if (left) leftSaves.current.set(row.id, rebase(left).config);
    const page = sent ? rebase(sent).config : undefined;
    setEngagement((current) => (current === sent && page ? page : rebase(current).config));
    if (dataMode === "backend") setEngagements((current) => (current ?? []).map((item) => (item.id === row.id ? row : item)));
    return { page, notSaved: answer.facilities_not_saved ?? (lost ? FACILITIES_NOT_SAVED : null) };
  }

  /** The engagement as the server answered it, over the page's copy (which keeps what only the page has, such as who is
   *  signed in). Text the server only tidied (trimmed, lower-cased) keeps what is typed, so a cursor never jumps. */
  function withAnswer(current: EngagementConfig, row: BackendEngagement): EngagementConfig {
    const answer = engagementFromBackend(row);
    const tidied = (typed: string | undefined, saved: string | undefined) =>
      typed !== undefined && saved !== undefined && (typed.trim() === saved || typed.trim().toLowerCase() === saved) ? typed : saved;
    const contacts = answer.clientContacts?.map((c) => {
      const mine = current.clientContacts?.find((m) => m.id === c.id || (!m.id && m.email.trim().toLowerCase() === c.email));
      return mine ? { ...c, name: tidied(mine.name, c.name) ?? c.name, email: tidied(mine.email, c.email) ?? c.email } : c;
    });
    // A new contact still being typed (no name or email yet) was not sent: it stays on the page.
    const unsent = (current.clientContacts ?? []).filter((c) => !c.id && !contacts?.some((s) => s.email === c.email.trim().toLowerCase()) && (!c.name.trim() || !c.email.trim()));
    const team = answer.engagementTeam?.map((m) => {
      const mine = current.engagementTeam?.find((t) => t.id === m.id || (!t.id && t.login === m.login));
      return mine ? { ...m, name: tidied(mine.name, m.name) ?? m.name, title: tidied(mine.title, m.title) } : m;
    });
    const allContacts = contacts ? [...contacts, ...unsent] : undefined;
    return {
      ...current,
      ...answer,
      engagementName: tidied(current.engagementName, answer.engagementName),
      clientName: tidied(current.clientName, answer.clientName) ?? answer.clientName,
      ...(allContacts ? { clientContacts: allContacts, clientContact: allContacts[0] } : {}),
      ...(team ? { engagementTeam: team } : {}),
    };
  }

  /** The engagement is gone, or this user is no longer on it (404): back to the engagement list. */
  function engagementGone(engagementId: string) {
    if (!stillOpen(engagementId)) return;
    pendingSave.current = null;
    if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
    saveTimer.current = null;
    lastAnswer.current.delete(engagementId);
    setEngagements((current) => (current ?? []).filter((item) => item.id !== engagementId));
    stillOpen.markOpen("");
    setEngagement(EMPTY_ENGAGEMENT);
    clearLeftEngagement("empty_nothing_yet");
    setActiveView({ name: "setup" });
    setBackendError({
      title: "Engagement not found",
      message: "It may have been removed, or you are no longer on its team. Choose another engagement.",
    });
  }

  // Engagement setup, and Methodology review for its facility list, read a fresh copy of the engagement when they open
  // (not the list's copy). Edits still waiting to save win: the answer then only becomes the base of that save.
  const [readAgain, setReadAgain] = useState(0);
  useEffect(() => {
    const id = engagement.engagementId;
    if ((activeView.name !== "setup" && activeView.name !== "methodology") || !id) return;
    let active = true;
    getEngagement(id)
      .then((row) => {
        // The answer of a save on its way is newer than this one.
        if (!active || !stillOpen(id) || runningSaves.current.has(id)) return;
        const { notSaved } = takeAnswer(row);
        if (notSaved) sayFacilitiesNotSaved(id, notSaved);
        const kept = lastAnswer.current.get(id) ?? row;
        // What is typed and not saved yet, or could not be saved, stays on the page.
        if (!pendingSave.current && failedSave.current?.engagementId !== id) setEngagement((current) => (current.engagementId === id ? withAnswer(current, kept) : current));
      })
      .catch((error: unknown) => {
        if (!active || handleSessionEnded(error)) return;
        if (error instanceof ApiError && error.status === 404) engagementGone(id);
        // Any other failure: the copy already on the page stays, and the next save says if the server is unreachable.
      });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reads once per opening of either page for this engagement
  }, [activeView.name, engagement.engagementId, readAgain]);

  /** Saves the recalculation inputs now, folding in any Setup edit still waiting to save. */
  async function saveRecalculationInputs(recalculation: RecalculationSettings) {
    if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
    saveTimer.current = null;
    if (dataMode === "fixture") {
      const next = withDemoGroupIds({ ...(pendingSave.current ?? engagement), recalculation }, demoEngagement());
      pendingSave.current = null;
      setDemoEngagement(next);
      setEngagement(next);
      // The inputs are the engagement's settings: a sign-off that depends on them may now be stale.
      setSignoffsNudge((n) => n + 1);
      return;
    }
    let page: EngagementConfig = engagement;
    if (runningSaves.current.size) {
      await savesDone();
      const saved = lastAnswer.current.get(page.engagementId);
      const failed = failedSave.current?.engagementId === page.engagementId ? failedSave.current : null;
      page = failed ?? (saved ? withAnswer(page, saved) : page);
    }
    const next = { ...(pendingSave.current ?? page), recalculation };
    pendingSave.current = null;
    const last = lastAnswer.current.get(next.engagementId);
    const row = await runSave(next.engagementId, () => saveEngagement(next, last));
    const carried = facilitiesEdited(next, last?.settings ?? {});
    const { notSaved } = takeAnswer(row, next, carried);
    if (carried || notSaved) sayFacilitiesNotSaved(row.id, notSaved);
    if (stillOpen(row.id)) {
      const saved = (row.settings?.recalculation as RecalculationSettings | undefined) ?? recalculation;
      const withInputs = (config: EngagementConfig): EngagementConfig => ({ ...config, recalculation: saved });
      setEngagement(withInputs);
      if (pendingSave.current) pendingSave.current = withInputs(pendingSave.current);
    }
    adoptSavedGroups(row);
    setSignoffsNudge((n) => n + 1);
  }

  /** The server gives every vehicle group an id when it is first saved. Take the ids of the groups added since
   *  the last save, here and in a Setup save still waiting, so the next save sends them back. */
  function adoptSavedGroups(row: BackendEngagement) {
    if (!stillOpen(row.id)) return;
    const recalculation = (row.settings?.recalculation ?? {}) as { vehicle_groups?: VehicleGroupSetting[] };
    setEngagement((current) => adoptGroupIds(current, recalculation.vehicle_groups));
    if (pendingSave.current) pendingSave.current = adoptGroupIds(pendingSave.current, recalculation.vehicle_groups);
  }

  /** Takes the reviewer lines the server answered with. The server owns them: the page, the list of
   *  engagements and a Setup save still waiting all carry the same list. An answer for an engagement that
   *  is no longer the open one is dropped (the user switched while the request ran). */
  function adoptLines(engagementId: string, answer: LineAnswer) {
    if (!stillOpen(engagementId)) return;
    const evidenceLines = answer.evidenceLines;
    setEngagement((current) => ({ ...current, evidenceLines }));
    if (pendingSave.current) pendingSave.current = { ...pendingSave.current, evidenceLines };
    setEngagements((current) =>
      (current ?? []).map((item) => (item.id === engagementId ? { ...item, settings: { ...item.settings, evidenceLines } } : item))
    );
    void refreshEvidenceActivity(engagementId);
  }

  /** Evidence line actions: each one is a request of its own, recorded by the server with who made it.
   *  They reject with the server's sentence (for example, a line the system already has). */
  async function createLine(entry: EvidenceLineSetting) {
    const id = engagement.engagementId;
    adoptLines(id, await createEvidenceLine(id, entry));
  }

  async function renameLine(line: CalculationLine, label: string) {
    const id = engagement.engagementId;
    adoptLines(id, await renameEvidenceLine(id, line.key, label));
  }

  async function deleteLine(line: CalculationLine): Promise<number> {
    const id = engagement.engagementId;
    const answer = await deleteEvidenceLine(id, line.key);
    adoptLines(id, answer);
    // The documents the delete moved come back whole, as saved: take them as they are (as a move does), so a
    // later save of one of them can't undo the move or carry another reviewer's older copy.
    if (stillOpen(id) && answer.documents) {
      const changed = answer.documents;
      if (dataMode === "backend") for (const [docId, decision] of Object.entries(changed)) workpaper.markSaved("document", docId, decision);
      setDocumentDecisions((cur) => ({ ...cur, ...changed }));
    }
    return answer.documents_moved ?? 0;
  }

  /** Takes the renamed fuels the server answered with, the same way as the lines (the server owns them). */
  function adoptFuelNames(engagementId: string, answer: FuelAnswer) {
    if (!stillOpen(engagementId)) return;
    const evidenceLevel2Names = answer.evidenceLevel2Names;
    if (evidenceLevel2Names) {
      setEngagement((current) => ({ ...current, evidenceLevel2Names }));
      if (pendingSave.current) pendingSave.current = { ...pendingSave.current, evidenceLevel2Names };
    }
    void refreshEvidenceActivity(engagementId);
  }

  async function renameFuel(category: string, level2: string, name: string) {
    const id = engagement.engagementId;
    adoptFuelNames(id, await renameEvidenceFuel(id, category, level2, name));
  }

  /** Deletes a fuel the reviewers made, with its lines. Resolves with how many documents moved to Unassigned supporting evidence. */
  async function deleteFuel(category: string, level2: string): Promise<number> {
    const id = engagement.engagementId;
    const answer = await deleteEvidenceFuel(id, category, level2);
    if (answer.evidenceLines) adoptLines(id, { evidenceLines: answer.evidenceLines });
    adoptFuelNames(id, answer);
    if (answer.documents) adoptDocuments(id, answer.documents);
    return answer.documents_moved ?? 0;
  }

  /** Takes the Block 1 folders the server answered with, the same way as the lines (the server owns them). */
  function adoptFolders(engagementId: string, answer: FolderAnswer) {
    if (!stillOpen(engagementId)) return;
    const evidenceFolders = answer.evidenceFolders;
    setEngagement((current) => ({ ...current, evidenceFolders }));
    if (pendingSave.current) pendingSave.current = { ...pendingSave.current, evidenceFolders };
    setEngagements((current) =>
      (current ?? []).map((item) => (item.id === engagementId ? { ...item, settings: { ...item.settings, evidenceFolders } } : item))
    );
    void refreshEvidenceActivity(engagementId);
  }

  /** The saved payloads of documents a folder action changed, taken as they are (as a move does). */
  function adoptDocuments(engagementId: string, changed: Record<string, DocumentDecision>) {
    if (!stillOpen(engagementId)) return;
    if (dataMode === "backend") for (const [docId, decision] of Object.entries(changed)) workpaper.markSaved("document", docId, decision);
    setDocumentDecisions((cur) => ({ ...cur, ...changed }));
  }

  async function createFolder(name: string) {
    const id = engagement.engagementId;
    adoptFolders(id, await createEvidenceFolder(id, name));
  }

  async function renameFolder(folder: TreeFolder, name: string) {
    const id = engagement.engagementId;
    adoptFolders(id, await renameEvidenceFolder(id, folder.folder_id, name));
  }

  async function deleteFolder(folder: TreeFolder): Promise<number> {
    const id = engagement.engagementId;
    const answer = await deleteEvidenceFolder(id, folder.folder_id);
    adoptFolders(id, answer);
    if (answer.documents) adoptDocuments(id, answer.documents);
    return answer.documents_moved ?? 0;
  }

  /** What the server recorded on the Evidence page, newest first (the Activity log reads it): the newest page. */
  async function refreshEvidenceActivity(engagementId: string = engagement.engagementId) {
    if (!engagementId) return;
    try {
      const page = await getEvidenceActivity(engagementId);
      if (!stillOpen(engagementId)) return;
      setEvidenceEvents(page.items);
    } catch {
      // The log is a read; the Evidence page keeps working without it.
    }
  }

  /** Moves one placement of a document on the server (409 when it was already moved from there). A document moved
   *  onto a line of another type is then read again as that type: the move is saved first, so if the read fails the
   *  document stays where it was put and the page says so. */
  async function moveDocumentPlacement(documentId: string, move: Placement, choice?: RereadChoice) {
    const id = engagement.engagementId;
    if (dataMode === "backend") {
      // Until the saved decisions have loaded, a move here could be judged against a stale document.
      if (!workpaper.loaded) throw new Error("Your saved work is still loading. Try again in a moment.");
      // A save of this document that is already on its way finishes first.
      await workpaper.whenSaved("document", documentId);
    }
    const { payload, reread } = await moveEvidenceDocument(id, documentId, move, choice);
    if (dataMode === "backend") workpaper.markSaved("document", documentId, payload);
    if (!stillOpen(id)) return;
    setDocumentDecisions((cur) => ({ ...cur, [documentId]: payload }));
    void refreshEvidenceActivity(id);
    if (reread && dataMode === "backend") void rereadAs(documentId, reread.canonical_type_id, reread.type_name);
  }

  /** "Place on <facility>": the reviewer takes Claude's suggestion, which is their own facility decision (audited). */
  async function placeDocumentOnFacility(documentId: string, facilityId: string) {
    const id = engagement.engagementId;
    if (dataMode === "backend") {
      if (!workpaper.loaded) throw new Error("Your saved work is still loading. Try again in a moment.");
      await workpaper.whenSaved("document", documentId);
    }
    const { payload } = await setDocumentFacility(id, documentId, facilityId, decisionsRef.current[documentId]?.facilityId ?? null);
    if (dataMode === "backend") workpaper.markSaved("document", documentId, payload);
    if (!stillOpen(id)) return;
    setDocumentDecisions((cur) => ({ ...cur, [documentId]: payload }));
    void refreshEvidenceActivity(id);
  }

  function changeEngagement(requested: EngagementConfig) {
    if (!stillOpen(requested.engagementId)) return; // an answer a page of an engagement since left was waiting for
    const next = dataMode === "fixture" ? withDemoGroupIds(requested, demoEngagement()) : requested;
    setEngagement(next);
    if (dataMode === "fixture") setDemoEngagement(next);
    // Demo and live save the same way: debounced, then PATCH (the demo backend answers it as staging does).
    if (!next.engagementId || setupReadOnly) return;
    pendingSave.current = next;
    if (saveTimer.current !== null) window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(flushEngagementSave, 700);
  }

  async function signOut() {
    flushEngagementSave();
    await savesDone(); // an edit made during a save goes after it
    try {
      await logout();
    } catch {
      // The cookie may already be gone; continue to the login page either way.
    }
    // The realm cookie stays, so this browser goes back to the same login page.
    window.location.assign(signInAgainPath("/") ?? "/sign-in");
  }

  function addAuditIntent(intent: SessionAuditEntry) {
    setAuditIntents((current) => [...current, intent]);
  }

  /** A company summary document, or one opened from a methodology source, that has no extracted values: it opens with its methodology facts. */
  function isSummaryView(documentId: string, field?: string): boolean {
    if (reviewValuesView.some((v) => v.documentId === documentId)) return false;
    return Boolean(field) || inSummaryBlock(documentId);
  }

  // "Add to request" on the open document: the same window as the document's row on Supporting documents.
  const [requestFor, setRequestFor] = useState<EvidenceItem | null>(null);
  const { show: flash, toast } = useToast();

  // Counts the source links clicked, so one clicked again shows its place again.
  const [sourceClicks, setSourceClicks] = useState(0);
  const sourceAt = activeView.name === "extraction" ? activeView.sourceAt : undefined;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const openedSource = useMemo(() => ({ at: sourceAt }), [sourceAt, sourceClicks]);

  function openExtraction(documentId: string, valueId?: string, at?: SourceAt, lineKey?: string, sourceAt?: OpenedPlace) {
    if (at || sourceAt) setSourceClicks((n) => n + 1);
    const next: WorkpaperView = {
      name: "extraction",
      documentId,
      mode: "snippet",
      valueId,
      ...(sourceAt ? { sourceAt } : {}),
      // A methodology source: open at the cited page with its quote highlighted.
      ...(at ? { field: at.fieldId, ...(at.entry !== null ? { entry: at.entry } : {}), ...(at.page ? { page: at.page } : {}) } : {}),
      ...(lineKey ? { lineKey } : {}),
    };
    // Another document opens in the same panel, in place of the one there.
    if (activeView.name === "extraction") leaving(() => history.replaceView(next));
    else setActiveView(next);
  }

  function uploadFiles(pick: UploadPick) {
    if (dataMode === "backend") {
      void handleUploadFiles(pick);
      return;
    }
    void handleFixtureUpload(pick);
  }

  // Fixture-mode upload: rows appear immediately, then progress as they process.
  async function handleFixtureUpload(pick: UploadPick) {
    // Folders and zips are unpacked here too; what can't be uploaded is told in the pop-up.
    const expanded = await expandUploads(pick);
    const files: File[] = [];
    const skipped: string[] = expanded.items.flatMap((item) => (item.reason && !item.open ? [`${item.path}: ${item.reason}`] : []));
    for (const item of expanded.items) {
      if (!item.open) continue;
      try {
        files.push(await item.open());
      } catch (error) {
        skipped.push(`${item.path}: ${error instanceof ZipError ? error.message : "Couldn't be unpacked."}`);
      }
    }
    setUploadSummary([
      ...expanded.summaries,
      ...skipped.slice(0, 5),
      ...(skipped.length > 5 ? [`And ${skipped.length - 5} more can't be read.`] : []),
    ]);
    const created = files.map((file) => makeUploadItem(file));
    if (created.length === 0) return;
    setEvidenceItems((cur) => [...created, ...cur]);
    setSessionUploads((cur) => [...created.map((c) => c.documentId), ...cur]);
    const patch = (id: string, next: Partial<EvidenceItem>) =>
      setEvidenceItems((cur) => cur.map((x) => (x.documentId === id ? { ...x, ...next } : x)));
    // Several files dropped together are one batch with a progress table, as on staging; the demo
    // backend scripts its reading over these files. A single file has no batch.
    const batchFiles = created.map((item) => ({ documentId: item.documentId, fileName: item.filename }));
    const aiTyped = created.length > 1 ? demoBatchAiTypeDocument(batchFiles) : null;
    setUploadBatchId(null);
    setBatchCreateFailed(false);
    if (created.length > 1) {
      createDocumentBatch(engagement.engagementId)
        .then((batchId) => {
          registerDemoBatch(batchId, batchFiles);
          setUploadBatchId(batchId);
        })
        .catch(() => setBatchCreateFailed(true));
    }
    created.forEach((item, i) => {
      window.setTimeout(() => patch(item.documentId, { processingState: "ingested" }), 700 + i * 140);
      window.setTimeout(() => {
        patch(item.documentId, classifyGuess(item.filename, engagement));
        // The type Claude suggested waits for a reviewer to confirm it.
        if (item.documentId === aiTyped)
          patch(item.documentId, { typeReviewBand: "needs_review", typeReviewReason: AI_TYPE.suggested, typeConfirmed: false });
      }, 1600 + i * 180);
    });
  }

  // A document the URL or history names that this engagement doesn't have (any longer): open
  // Evidence with a plain notice, never a blank page. Checked once the workspace has loaded.
  const workspaceLoaded = dataMode !== "backend" || (demoState !== "loading" && !!engagement.engagementId);
  useEffect(() => {
    if (activeView.name !== "extraction" || !workspaceLoaded) return;
    if (evidenceItems.some((i) => i.documentId === activeView.documentId)) return;
    history.replaceView({ name: "evidence" });
    queueMicrotask(() =>
      setBackendError({ title: "Couldn't open that document", message: "That document is no longer in this engagement." })
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeView, workspaceLoaded, evidenceItems]);

  // Screens that read the engagement's documents wait for them: loading while they are fetched, a
  // plain error if the fetch failed, and only then the screen (which may truly have 0 documents).
  const workspaceStatus: "loading" | "failed" | "ready" =
    dataMode !== "backend"
      ? "ready"
      : demoState === "loading"
        ? "loading"
        : demoState === "error_degraded" && evidenceItems.length === 0
          ? "failed"
          : "ready";
  const retryWorkspace = () => {
    if (!engagement.engagementId) {
      window.location.reload();
      return;
    }
    setDemoState("loading");
    void refreshBackendWorkspace();
  };
  // The schedule is asked for under the engagement's id, which a reload only learns once the
  // engagement has loaded: asking sooner is answered 404 and would send the reader to Evidence.
  const waitsForWorkspace =
    shownView.name === "schedule" ||
    shownView.name === "dashboard" ||
    shownView.name === "evidence" ||
    shownView.name === "requests" ||
    shownView.name === "coverage" ||
    shownView.name === "results" ||
    shownView.name === "output";

  const navCurrent: NavKey = navForView(shownView);
  const uploadSetupWarning = setupGapWarning(engagement);
  /** "Values waiting for review" (Requests): the review, at the first such value (Evidence if none are loaded). */
  function openFirstReview(documentIds?: string[]) {
    const next = firstValueToReview(reviewValuesView, documentIds);
    if (next) openExtraction(next.documentId, next.valueId);
    else setActiveView({ name: "evidence" });
  }

  /** A Dashboard section opens the page its figures come from, showing what they count. */
  function openFromDashboard(target: DashboardTarget) {
    if (target.to === "summary" || target.to === "supporting" || target.to === "blocked") {
      // The Dashboard counts every facility, so the page must not open narrowed to one.
      setEvidenceFacility(null);
      if (target.to !== "blocked") setEvidenceTab(target.to);
      setEvidenceFilter(target.to === "blocked" ? "blocked" : null);
      setActiveView({ name: "evidence" });
    } else if (target.to === "verification") setActiveView({ name: "results", box: target.box });
    else if (target.to === "setup") setActiveView({ name: "setup" });
    else setActiveView(target.to === "requests" ? { name: "requests" } : { name: "methodology" });
  }

  function onNavigate(key: NavKey) {
    if (key !== "upload" && activeView.name === "extraction") leaving(() => navigateTo(key));
    else navigateTo(key);
  }

  function navigateTo(key: NavKey) {
    if (key === "dashboard") setActiveView({ name: "dashboard" });
    else if (key === "setup") setActiveView({ name: "setup" });
    else if (key === "upload") setUploadOpen(true);
    else if (key === "requests") setActiveView({ name: "requests" });
    else if (key === "coverage") setActiveView({ name: "requests" });
    else if (key === "methodology") setActiveView({ name: "methodology" });
    else if (key === "results") setActiveView({ name: "results" });
    else if (key === "output") setActiveView({ name: "output" });
    else if (key === "evidence") setActiveView({ name: "evidence" });
  }

  /**
   * A reply file was saved or used to replace a document (the server placed it: requests.md, save / replace). Live:
   * Supporting documents is read again. The demo adds the document the demo backend made, with the seeded bill's
   * values, where it was put (and the Summary documents folder it may have made).
   */
  function replyFileFiled(filed: ReplyFileFiled) {
    if (dataMode !== "fixture") {
      void refreshBackendWorkspace();
      return;
    }
    const { answer, file, askId } = filed;
    const fixture = REPLY_FILE_DOCUMENTS[file.name];
    const id = answer.document_id;
    const base = makeUploadItem(new File([], file.name));
    const replaced = answer.replaced_document_id ?? null;
    const item: EvidenceItem = {
      ...base,
      documentId: id,
      downloadUrl: file.url ?? `#/${id}`,
      // A file the demo can't read lands like an upload that couldn't be read: no type, no values.
      processingState: fixture ? "extracted" : "ingested",
      ...(fixture?.item ?? {}),
      relationships: replaced ? [{ kind: "supersedes", otherDocumentId: replaced }] : [],
      fromRequestId: askId,
      // A Summary documents folder is a folder of Block 1: the document sits in Block 1 (its folder is its decision).
      requestPlacement: answer.folder_key.startsWith("folder:") ? "block:summary" : answer.folder_key,
    };
    setEvidenceItems((cur) => [
      item,
      ...cur.map((d) => (d.documentId === replaced ? { ...d, relationships: [...d.relationships, { kind: "superseded_by" as const, otherDocumentId: id }] } : d)),
    ]);
    if (fixture) setReviewValues((cur) => [...cur, ...fixture.values(id, file.name)]);
    // A folder the save made: the engagement's folders as the demo backend now has them.
    if (answer.created_folder) setEngagement((cur) => ({ ...cur, evidenceFolders: demoEngagement()?.evidenceFolders ?? cur.evidenceFolders }));
    // Its folder in Summary documents is its decision, as the demo backend saved it: kept with the app's decisions.
    const decision = demoDecisions().get(id);
    if (decision?.folderId) adoptDocuments(engagement.engagementId, { [id]: decision });
  }


  /** Close a request (POST .../resolve with what answered it and a note). The demo backend answers the same route,
   *  then the demo's own store records it. */
  async function resolveRequest(askId: string, resolution: { link?: string | null; note?: string | null }) {
    if (dataMode !== "fixture") return requests.resolveAsk(askId, resolution);
    await api(`/engagements/${encodeURIComponent(engagement.engagementId)}/requests/${encodeURIComponent(askId)}/resolve`, {
      method: "POST",
      body: { link: resolution.link ?? null, note: resolution.note ?? null },
    });
    requests.resolveAsk(askId, resolution);
  }

  /** New request (W-06): with files, the multipart create (DA-2), one Idempotency-Key per submit; without, the plain
   *  create. The demo backend answers the multipart route (the opening message is its), then the demo's own store
   *  keeps the request under the id it answered with; a repeat of the same submit is the same request. */
  async function saveNewRequest(draft: AskDraft, attached?: AttachedFiles): Promise<Ask> {
    if (dataMode !== "fixture") return backendRequests.saveAsk(draft, attached);
    if (!attached?.files.length) return fixtureRequests.saveAsk(draft);
    const body = requestBodyFromDraft(`ASK-${attached.idempotencyKey}`, draft);
    const answer = await createRequestWithFiles(engagement.engagementId, body, attached.files, attached.idempotencyKey).catch((error: unknown) => {
      throw new RequestActionError(requestActionMessage(error, "create"), error instanceof ApiError ? error.status : null);
    });
    // The demo saves its replies (the opening message is one) with the rest of its state.
    setRequestReplies({ ...demoRepliesSnapshot() });
    return fixtureRequests.asks.find((a) => a.id === answer.id) ?? fixtureRequests.saveAsk({ ...draft, id: answer.id });
  }

  /** Reopen a closed request in one click (POST .../reopen, no body). The demo backend answers the same route, then the
   *  demo's own store keeps its answer. */
  async function reopenRequest(askId: string) {
    if (dataMode !== "fixture") return backendRequests.reopenAsk(askId);
    const answer = await api<Ask>(`/engagements/${encodeURIComponent(engagement.engagementId)}/requests/${encodeURIComponent(askId)}/reopen`, { method: "POST" });
    fixtureRequests.reopenAsk(askId, answer);
  }
  const sessionUploadItems = sessionUploads
    .map((id) => evidenceItems.find((i) => i.documentId === id))
    .filter((i): i is EvidenceItem => Boolean(i));

  /** Evidence edits in backend mode become saved decisions; a new type re-reads the document. */
  function changeEvidence(updater: (cur: EvidenceItem[]) => EvidenceItem[]) {
    if (dataMode !== "backend") {
      setEvidenceItems(updater);
      return;
    }
    const before = new Map(evidenceView.map((item) => [item.documentId, item]));
    const after = updater(evidenceView);
    const changes: Record<string, DocumentDecision> = {};
    const retype: { documentId: string; typeId: string }[] = [];
    for (const item of after) {
      const prior = before.get(item.documentId);
      if (!prior) continue;
      const decision = decisionFromEdit(prior, item, documentDecisions[item.documentId]);
      if (!decision) continue;
      changes[item.documentId] = decision;
      const typeId = item.detectedType ? BACKEND_TYPE_IDS[item.detectedType] : undefined;
      if (item.detectedType !== prior.detectedType && typeId) retype.push({ documentId: item.documentId, typeId });
    }
    if (Object.keys(changes).length) setDocumentDecisions((cur) => ({ ...cur, ...changes }));
    for (const { documentId, typeId } of retype) void rereadAs(documentId, typeId);
  }

  /** Ask for a document to be read as a type the reviewer set. A read that is only queued is
   *  followed by the runs hook; its failure is told when it finishes (handleReadsFinished). */
  async function rereadAs(documentId: string, typeId: string, typeName?: string) {
    const title = "Couldn't read the document as that type";
    // A move onto a line of another type shows "Re-reading as <type>…" on the document's row until the read ends.
    const showOnRow = (state: RereadState | null) =>
      setRereads((cur) => {
        const { [documentId]: _gone, ...rest } = cur;
        void _gone;
        return state ? { ...rest, [documentId]: state } : rest;
      });
    const engagementId = engagement.engagementId;
    // The server keeps what became of the read, so the wait and a failure survive a reload (best effort: the
    // row already shows it, and a document that was not moved by a re-read has nothing to keep).
    const keep = (state: "pending" | "failed" | "done", message?: string) => {
      if (typeName) movedRereads.current.add(documentId);
      if (dataMode === "backend" && movedRereads.current.has(documentId)) {
        void setRereadState(engagementId, documentId, state, message).catch(() => undefined);
        if (state === "done" || state === "failed") movedRereads.current.delete(documentId);
      }
    };
    if (typeName) {
      showOnRow({ typeId, typeName, status: "reading" });
      keep("pending");
    }
    const say = (message: string) => {
      if (stillOpen(engagementId)) setBackendError({ title, message });
    };
    const failed = (message: string) => {
      if (typeName) showOnRow({ typeId, typeName, status: "failed", message });
      keep("failed", message);
    };
    try {
      const run = await requestRead(documentId, typeId);
      if (isActiveRun(run)) {
        rereadRuns.current.set(run.run_id, title);
        reads.track(run);
        return;
      }
      await refreshBackendWorkspace("populated");
      if (run.status === "failed") {
        failed(readFailureMessage(run));
        say(readFailureMessage(run));
      } else {
        showOnRow(null);
        keep("done");
      }
    } catch (error) {
      if (handleSessionEnded(error)) return;
      failed(userFacingApiError(error));
      say(userFacingApiError(error));
    }
  }

  /** Sends the given tasks one at a time (utils/uploadRunner.ts has the rules: one upload id per row so a
   *  retry never makes a second document, Cancel, and never sending into another engagement). */
  async function runUploads(
    engagementId: string,
    taskIds: string[],
    batch: UploadBatch,
    batchId: string | undefined,
    signal: AbortSignal
  ) {
    const patchTask = (id: string, next: Partial<UploadTask>) =>
      setUploadTasks((current) => current.map((task) => (task.id === id ? { ...task, ...next } : task)));
    return runUploadQueue(taskIds, {
      engagementId,
      isCurrent: () => activeEngagementId.current === engagementId && !unmounted.current,
      signal,
      batchId,
      items: uploadItems.current,
      clientIds: uploadClientIds.current,
      patch: patchTask,
      upload: uploadDocumentWithProgress,
      retryAfter: (error) => {
        const busy = error instanceof ApiError && [429, 502, 503, 504].includes(error.status);
        return {
          retry: busy || error instanceof UploadInterruptedError,
          seconds: error instanceof ApiError ? error.retryAfter : null,
        };
      },
      describe: userFacingApiError,
      onSessionEnded: (error) => {
        if (!handleSessionEnded(error)) return false;
        setIsUploading(false);
        return true;
      },
      onNotUploaded: (taskId, item, reason, retryable) => {
        patchTask(taskId, { stage: "not_uploaded", progress: 0, error: reason, retryable });
        batch.notUploaded.set(taskId, reason.includes(item.name) ? reason : `${item.path}: ${reason}`);
        if (retryable) uploadRetryIds.current.add(taskId);
      },
      onStoredButFailed: (taskId, item, reason) => {
        patchTask(taskId, { stage: "failed", error: reason });
        batch.notRead.push(`${item.path}: ${reason}`);
      },
      onStored: async (uploaded, file, item, taskId) => {
        batch.names.set(uploaded.document_id, item.path);
        patchTask(taskId, { stage: "reading", progress: 1, documentId: uploaded.document_id });
        setEvidenceItems((current) => [
          {
            documentId: uploaded.document_id,
            filename: uploaded.file_name,
            downloadUrl: undefined,
            format: file.name.toLowerCase().endsWith(".pdf") ? "pdf" : "other",
            uploadedBy: { id: uploaded.uploaded_by, name: uploaded.uploaded_by_name || uploaded.uploaded_by, actorType: "preparer" },
            uploadedAt: uploaded.uploaded_at,
            evidenceClass: "main",
            disposition: "active",
            processingState: "not_ingested",
            haltReason: null,
            detectedType: null,
            typeReviewBand: null,
            typeReviewReason: null,
            facilityState: "unresolved",
            facilityId: null,
            facilityName: null,
            facilityCount: null,
            periodState: "unresolved",
            periodStart: null,
            periodEnd: null,
            fieldsExpected: 0,
            fieldsExpectedDisplay: null,
            fieldsExtracted: 0,
            documentProperties: [],
            relationships: [],
            reviewArea: null,
            note: null,
          },
          ...current.filter((existing) => existing.documentId !== uploaded.document_id),
        ]);
        setDemoState("populated");
        // Queued, the read is only started: the runs hook follows it and the next file goes up. Inline,
        // this waits for the read itself. A document the server already had (a retried upload) comes
        // with its read, so no second read is asked for.
        const start = await readAfterUpload(uploaded);
        if (start.kind === "reading") {
          reads.track(start.run);
        } else if (start.kind === "done") {
          patchTask(taskId, { stage: "done" });
        } else {
          patchTask(taskId, { stage: "failed", error: start.reason });
          batch.notRead.push(`${item.path}: ${start.reason}`);
        }
      },
    });
  }

  async function handleUploadFiles(pick: UploadPick) {
    if (dataMode !== "backend") return;
    if (!engagement.engagementId) {
      setBackendError({ title: "Couldn't upload", message: "Create or pick an engagement in Engagement setup before uploading." });
      return;
    }
    if (pick.sources.length === 0 && pick.refused.length === 0) return;
    if (uploadRunning.current) {
      // One upload at a time: a second pick would reset the list under the one in progress.
      setUploadNotice("Another upload is still running. Wait for it to finish, or cancel it, then add these again.");
      return;
    }
    uploadRunning.current = true;
    setUploadNotice(null);
    const engagementId = engagement.engagementId; // fixed for this whole upload
    uploadEngagementId.current = engagementId;
    const controller = new AbortController();
    uploadAbort.current = controller;
    setIsUploading(true);
    setBackendError(null);
    setUploadTasks([]);
    setUploadSummary([]);
    setUnpackNote("Looking through what you added…");
    let expanded;
    try {
      expanded = await expandUploads(pick, { signal: controller.signal, onProgress: (note) => stillOpen(engagementId) && setUnpackNote(note) });
    } catch {
      if (!stillOpen(engagementId)) return; // leaving it stopped this upload
      setUnpackNote(null);
      setIsUploading(false);
      uploadRunning.current = false;
      setBackendError({ title: "Couldn't upload", message: "Couldn't look through what you added. Try again." });
      return;
    }
    if (!stillOpen(engagementId)) return;
    setUnpackNote(null);
    if (controller.signal.aborted) {
      setIsUploading(false);
      uploadRunning.current = false;
      return;
    }
    setUploadSummary(expanded.summaries);
    // A file no parser can read is set aside as not uploaded and never sent.
    const tasks = uploadTasksForItems(expanded.items, Date.now().toString(36));
    uploadItems.current = new Map(tasks.map((task, index) => [task.id, expanded.items[index]]));
    uploadClientIds.current = new Map(tasks.map((task) => [task.id, newUploadId()]));
    uploadRetryIds.current = new Set();
    setUploadTasks(tasks);
    // One line per file for the Evidence banner: not uploaded, then uploaded but not read. Reads
    // that fail after the upload has moved on (queued reads) are added by handleReadsFinished.
    const batch: UploadBatch = {
      notUploaded: new Map(
        tasks.flatMap((task) =>
          task.stage === "not_uploaded" && task.error
            ? [[task.id, task.error.includes(task.filename) ? task.error : `${task.path ?? task.filename}: ${task.error}`] as [string, string]]
            : []
        )
      ),
      notRead: [],
      names: new Map(),
    };
    uploadBatch.current = batch;
    const waiting = tasks.filter((task) => task.stage === "waiting").map((task) => task.id);
    // Several files at once are one batch with one progress table. A batch that can't be made
    // is not worth stopping the upload for: the files go up without one.
    let batchId: string | undefined;
    setUploadBatchId(null);
    setBatchCreateFailed(false);
    if (waiting.length > 1) {
      try {
        batchId = await createDocumentBatch(engagement.engagementId);
        if (stillOpen(engagementId)) setUploadBatchId(batchId);
      } catch (error) {
        if (handleSessionEnded(error)) {
          setIsUploading(false);
          uploadRunning.current = false;
          return;
        }
        if (stillOpen(engagementId)) setBatchCreateFailed(true);
      }
    }
    uploadBatchRef.current = batchId;
    const outcome = await runUploads(engagementId, waiting, batch, batchId, controller.signal);
    finishUpload(engagementId, outcome, waiting.length > 0, batch);
  }

  /** The end of a run: refresh and report only if the person is still in the engagement it belonged to. */
  async function finishUpload(engagementId: string, outcome: "finished" | "ended", sent: boolean, batch: UploadBatch) {
    const stillHere = activeEngagementId.current === engagementId && !unmounted.current;
    if (outcome === "ended" || !stillHere) {
      if (stillHere) setIsUploading(false);
      uploadRunning.current = false;
      return;
    }
    if (sent) await refreshBackendWorkspace("populated");
    if (!stillOpen(engagementId)) return;
    showUploadProblems(batch);
    setIsUploading(false);
    uploadRunning.current = false;
  }

  /** Stops looking through folders and zips, and stops sending the files not yet sent. */
  function cancelUpload() {
    uploadAbort.current?.abort();
  }

  /** Sends again only the files that failed because of a hiccup. */
  async function retryFailedUploads() {
    const ids = Array.from(uploadRetryIds.current);
    const engagementId = uploadEngagementId.current;
    if (ids.length === 0 || uploadRunning.current || engagementId !== activeEngagementId.current) return;
    uploadRunning.current = true;
    uploadRetryIds.current = new Set();
    const controller = new AbortController();
    uploadAbort.current = controller;
    const batch = uploadBatch.current;
    for (const id of ids) batch.notUploaded.delete(id);
    setUploadTasks((current) =>
      current.map((task) => (ids.includes(task.id) ? { ...task, stage: "waiting", progress: 0, error: undefined, retryable: false } : task))
    );
    setIsUploading(true);
    setBackendError(null);
    const outcome = await runUploads(engagementId, ids, batch, uploadBatchRef.current, controller.signal);
    await finishUpload(engagementId, outcome, true, batch);
  }

  async function handleProcessDocument(documentId: string) {
    if (dataMode !== "backend") return;
    setBackendError(null);
    const title = "Couldn't read the document";
    try {
      const run = await requestRead(documentId);
      if (isActiveRun(run)) {
        rereadRuns.current.set(run.run_id, title);
        reads.track(run);
        return;
      }
      await refreshBackendWorkspace("populated");
      if (run.status === "failed" && stillOpen(engagement.engagementId)) setBackendError({ title, message: readFailureMessage(run) });
    } catch (error) {
      if (handleSessionEnded(error)) return;
      await refreshBackendWorkspace();
      if (stillOpen(engagement.engagementId)) setBackendError({ title, message: userFacingApiError(error) });
    }
  }

  // The facilities Methodology review shows, as the Supporting documents tree last read them.
  const [offeredFacilities, setOfferedFacilities] = useState<FacilityOption[]>();
  // PRO-181: each list's documents in its own order; the panel steps through the list of the screen under it.
  const [documentOrders, setDocumentOrders] = useState<Record<string, ListedDocument[]>>({});
  const orderEvidence = useCallback((list: ListedDocument[]) => setDocumentOrders((cur) => ({ ...cur, evidence: list })), []);
  const orderSchedule = useCallback((list: ListedDocument[]) => setDocumentOrders((cur) => ({ ...cur, schedule: list })), []);
  // Backend mode: the evidence as the screens show it (Setup facility, period, decisions).
  const facts = useMemo(() => documentFacts(workspaceFields), [workspaceFields]);
  const evidenceView = useMemo(
    () =>
      dataMode === "backend"
        ? withAutoRead(
            withReadingState(applyDocumentView(evidenceItems, facts, documentDecisions, engagement.facilities, engagement.clientName, offeredFacilities), reads.runs),
            autoRead
          )
        : evidenceItems,
    [dataMode, evidenceItems, facts, documentDecisions, engagement.facilities, engagement.clientName, reads.runs, autoRead, offeredFacilities]
  );
  // The data quality checks behind the Evidence screen's Issue column (backend mode), fetched
  // again when the documents or the reviewer's decisions change.
  const [qualityChecks, setQualityChecks] = useState<QualityCheck[] | undefined>(undefined);
  const evidenceSignature = useMemo(
    () => evidenceView.map((e) => `${e.documentId}:${e.processingState}:${e.disposition}:${e.relationships.length}`).join("|"),
    [evidenceView]
  );
  useEffect(() => {
    if (dataMode !== "backend" || shownView.name !== "evidence" || !engagement.engagementId) return;
    let live = true;
    getRecalculation(engagement.engagementId)
      .then((result) => {
        if (live) setQualityChecks(result.quality_checks);
      })
      .catch(() => {
        // The Issue column then shows the document's own issues only.
      });
    return () => {
      live = false;
    };
  }, [dataMode, shownView.name, engagement.engagementId, evidenceSignature]);
  // Opening Requests or Findings reads the tree again, so their count is as fresh as the Dashboard's.
  const countScreen = activeView.name === "requests" || activeView.name === "output" ? activeView.name : "";
  // Where each document sits, read from the Evidence tree (never filtered), again when the documents, a
  // placement or a read changes. Backend mode only. A failed read is shown, with a way to retry; the review
  // screen waits for it and never guesses from the document's type.
  useEffect(() => {
    if (dataMode !== "backend" || !engagement.engagementId) return;
    let live = true;
    getEvidenceTree(engagement.engagementId)
      .then((tree) => {
        if (!live) return;
        setPlacements(placementOfDocuments(tree));
        setSummaryRecords(summaryRecordsOfDocuments(tree));
        setDocumentLines(linesOfDocuments(tree));
        setValueTotals({ id: engagement.engagementId, totals: serverValueTotals(tree) });
        setRequestRows(requestRowsOf(tree));
        setPlacementsError(null);
      })
      .catch((error: unknown) => {
        if (!live || handleSessionEnded(error)) return;
        setValueTotals(null); // a count that can't be read is not shown
        setPlacementsError(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
    // handleSessionEnded changes every render; the placements load when these change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataMode, engagement.engagementId, evidenceSignature, documentDecisions, workspaceFields, placementsRetry, treeNudge, arrivalsKey, countScreen]);
  const placementsReady = placements !== null && placementsError === null;

  /** Block 1 is decided by where a document sits, never by its type: reference documents carry no values to accept. One
   *  with records elsewhere too is opened for those. */
  function inSummaryBlock(documentId: string): boolean {
    return placements?.get(documentId) === "summary";
  }

  // A document opened from a link, a dashboard or after a reload lands on the tab that holds it.
  const tabSyncedFor = useRef<string | null>(null);
  useEffect(() => {
    if (activeView.name !== "extraction") {
      tabSyncedFor.current = null;
      return;
    }
    const where = placements?.get(activeView.documentId);
    if (!where || tabSyncedFor.current === activeView.documentId) return;
    tabSyncedFor.current = activeView.documentId;
    if (where === "summary" || where === "supporting") setEvidenceTab(where); // Block 2 shows on both tabs: stay
  }, [activeView, placements]);

  const reviewValuesView = useMemo(() => {
    // A card's latest request decides whether it is requested, in the session and after a reload.
    // What sits in Block 1 is reference only: none of its values is offered for review or counted.
    // A document replaced from Requests stays on record and opens read-only: the tree's superseded rows say which.
    const supersededBy = new Map((requestRows?.superseded ?? []).map((r) => [r.document_id, r.supersededBy?.file_name ?? "a newer document"]));
    // The record periods are worked out again here, so a date decided in the session shows on its record's cards.
    const settled = withRecordPeriods(withRequestsFromAsks(reviewValues, requests.asks))
      .map((v) => (supersededBy.has(v.documentId) ? { ...v, withdrawn: true, withdrawnReason: `Superseded by ${supersededBy.get(v.documentId)}. Kept on record.` } : v))
      .filter((v) => !isReferenceValue(v, placements, summaryRecords));
    if (dataMode !== "backend") return settled;
    const byId = new Map(evidenceView.map((item) => [item.documentId, item]));
    return settled.map((value) => {
      const item = byId.get(value.documentId);
      if (!item) return value;
      return {
        ...value,
        facilityId: item.facilityId,
        notYetKnown: !item.facilityId,
        documentType: item.detectedType ?? value.documentType,
        withdrawn: item.disposition === "withdrawn" || Boolean(value.withdrawn),
        withdrawnReason: item.disposition === "withdrawn" ? "Document withdrawn; it is left out of the results." : value.withdrawnReason,
      };
    });
  }, [dataMode, reviewValues, evidenceView, requests.asks, requestRows, placements, summaryRecords]);
  // Demo: the demo backend's Accept all reads the values as the document view shows them. Set while rendering.
  if (dataMode === "fixture") setDemoReviewView(reviewValuesView);
  // Demo: the demo backend answers the plain workspace reads (documents, runs, workpaper items) from the app's own
  // state, and builds the activity feed from the demo's own history. Set while rendering.
  if (dataMode === "fixture") {
    setDemoWorkspace({ evidence: evidenceView, findings: verification.findings, examinations: verification.examinations, documents: documentDecisions });
    setDemoActivitySources({
      evidence: evidenceView,
      values: reviewValuesView,
      asks: requests.asks,
      findings: verification.findings,
      intents: auditIntents,
      evidenceEvents,
      methodology: methodology.log,
    });
  }
  // The demo reads the tree's from-request rows from the demo backend (live, the placements read above gives them).
  useEffect(() => {
    if (dataMode !== "fixture" || !engagement.engagementId) return;
    let live = true;
    getEvidenceTree(engagement.engagementId)
      .then((tree) => {
        if (live) setRequestRows(requestRowsOf(tree));
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [dataMode, engagement.engagementId, arrivalsKey, evidenceSignature]);
  // The banner: read when Supporting documents opens, and again after a save, replace, accept or finished read.
  // Sign-offs: read when Methodology review, Verification or Supporting documents opens, and again after anything that can make one stale
  // (requests.md "Stale sign-off"): a Methodology decision or a line decision (their screens call refresh), a value
  // accepted or corrected and Accept all (arrivalsKey), a document moved or set aside (documentDecisions, the
  // documents), a Setup save (setupSave.savedAt).
  const signoffScreen = shownView.name === "methodology" || shownView.name === "results" || shownView.name === "evidence";
  useEffect(() => {
    if (!signoffScreen || !engagement.engagementId) return;
    let live = true;
    const id = engagement.engagementId;
    getSignoffs(id)
      .then(({ items }) => {
        if (!live || !stillOpen(id)) return;
        setSignoffStates(new Map(items.map((s) => [signoffKey(s), s])));
        setSignoffsReadFor(id);
        if (dataMode === "fixture") setDemoSignoffsCopy(demoSignoffsSnapshot());
      })
      .catch((error: unknown) => {
        if (!live || handleSessionEnded(error)) return;
        setSignoffsReadFor(null);
        // Only the contract's code sends the page back to the engagement list (a bare 404 is not that).
        if (signoffCode(error) === "engagement_not_found") engagementGone(id);
      });
    return () => {
      live = false;
    };
    // handleSessionEnded, stillOpen and engagementGone change every render; the states load when these change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signoffScreen, engagement.engagementId, signoffsNudge, arrivalsKey, documentDecisions, evidenceSignature, setupSave.savedAt]);
  // The Activity log's routes (activity-log.md). The export is a normal browser download: live, a link to the CSV
  // route with the current filters; the demo has no server to link to, so it saves the demo backend's CSV as a file.
  const activityApi = useMemo<ActivityApi>(() => {
    const id = engagement.engagementId;
    const download = (href: string, filename?: string) => {
      const link = document.createElement("a");
      link.href = href;
      if (filename) link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
    };
    return {
      load: (filters, cursor) => getActivity(id, filters, cursor),
      members: () => getEngagementMembers(id).then((answer) => answer.items),
      exportCsv: (filters) => {
        if (dataMode !== "fixture") {
          download(activityExportPath(id, filters));
          return;
        }
        const query = new URLSearchParams();
        if (filters.types?.length) query.set("types", filters.types.join(","));
        if (filters.userId) query.set("user_id", filters.userId);
        const url = URL.createObjectURL(new Blob([demoActivityCsv(id, query)], { type: "text/csv;charset=utf-8" }));
        download(url, `activity-${id.slice(0, 8)}-${new Date().toISOString().slice(0, 10).replaceAll("-", "")}.csv`);
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      },
    };
  }, [dataMode, engagement.engagementId]);
  // The Activity log page (SHOW_NEW_ACTIVITY_LOG): live data only; the demo keeps the drawer.
  const activityPage = SHOW_NEW_ACTIVITY_LOG && dataMode === "backend";
  const activityLogApi = useMemo<ActivityLogApi>(() => {
    const id = engagement.engagementId;
    return {
      load: (filters, cursor) => getActivityLog(id, filters, cursor),
      exportCsv: (filters) => {
        const link = document.createElement("a");
        link.href = activityLogExportPath(id, filters);
        document.body.appendChild(link);
        link.click();
        link.remove();
      },
    };
  }, [engagement.engagementId]);
  // The comment routes for this engagement; the demo backend answers them in the demo.
  const notesApi = useMemo(() => {
    const id = engagement.engagementId;
    return {
      list: (t: Parameters<typeof listComments>[1]) => listComments(id, t),
      add: (t: Parameters<typeof addComment>[1], body: string) => addComment(id, t, body),
      edit: (commentId: string, body: string) => editComment(id, commentId, body),
      remove: (commentId: string) => deleteComment(id, commentId),
      versions: (commentId: string) => commentVersions(id, commentId),
    };
  }, [engagement.engagementId]);
  // Note badges: one summary read when a screen with note icons opens, and again after any note change.
  const notesScreen =
    shownView.name === "methodology" ||
    shownView.name === "results" ||
    shownView.name === "schedule" ||
    shownView.name === "requests" ||
    shownView.name === "coverage";
  useEffect(() => {
    if (!notesScreen || !engagement.engagementId) return;
    let live = true;
    const id = engagement.engagementId;
    commentSummary(id)
      .then(({ items }) => {
        if (live && stillOpen(id)) setNoteCounts(new Map(items.map((i) => [summaryKey(i), i.count])));
      })
      .catch((error: unknown) => {
        if (live) handleSessionEnded(error);
      });
    return () => {
      live = false;
    };
    // handleSessionEnded and stillOpen change every render; the summary loads when these change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notesScreen, engagement.engagementId, notesChanged]);
  const evidenceOpen = shownView.name === "evidence";
  useEffect(() => {
    if (!evidenceOpen || !engagement.engagementId || (dataMode !== "fixture" && dataMode !== "backend")) return;
    let live = true;
    const id = engagement.engagementId;
    getArrivals(id)
      .then((answer) => {
        if (live && stillOpen(id)) setArrivals(answer);
      })
      .catch((error: unknown) => {
        if (live) handleSessionEnded(error);
      });
    return () => {
      live = false;
    };
    // handleSessionEnded and stillOpen change every render; the arrivals load when these change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataMode, evidenceOpen, engagement.engagementId, arrivalsKey]);
  async function dismissArrivalBanner() {
    const id = engagement.engagementId;
    const { dismissed_at } = await dismissArrivals(id);
    if (!stillOpen(id)) return;
    // Hidden from the server's answer; the red dots are the tree's and stay.
    setArrivals((cur) => {
      if (!cur) return cur;
      const left = cur.arrivals.filter((a) => a.at > dismissed_at);
      return { arrivals: left, count: left.length, dismissed_at };
    });
    // The demo keeps the dismissal with its state, so it survives a reload.
    if (dataMode === "fixture") setRequestReplies(demoRepliesSnapshot());
  }
  const backendCoverage = useBackendCoverage(
    engagement.engagementId,
    // Coverage is read only while it is shown (SHOW_COVERAGE).
    SHOW_COVERAGE && dataMode === "backend" && (shownView.name === "requests" || shownView.name === "coverage"),
    handleSessionEnded
  );
  // What the demo's assistant may look things up in: the engagement as the screens show it.
  const assistantData = useMemo(
    () =>
      dataMode === "fixture"
        ? {
                  engagement,
                  evidence: evidenceView,
                  values: reviewValuesView,
                  asks: requests.asks,
                  coverage: coverageRules,
                  resultLines: verificationLines,
                  examinations: verification.examinations,
                  findings: verification.findings,
                  activity: engagementActivity({
                    evidence: evidenceView,
                    values: reviewValuesView,
                    asks: requests.asks,
                    findings: verification.findings,
                    intents: auditIntents,
                    evidenceEvents,
                    methodology: methodology.log,
                  }),
                  figures: dashboardFigures({
                    evidence: evidenceView,
                    values: reviewValuesView,
                    asks: requests.asks,
                    findings: verification.findings,
                    examinations: verification.examinations,
                    coverage: coverageRules,
                    calculatedIds: testedExaminationKeys(verificationLines),
                  }),
                }
        : null,
    [dataMode, engagement, evidenceView, reviewValuesView, requests.asks, verification.examinations, verification.findings, auditIntents, evidenceEvents, methodology.log]
  );
  if (!mounted) {
    return <div className="s1-signin" aria-hidden />;
  }

  if (sessionEnded) {
    return <SessionEndedPanel next={window.location.pathname + window.location.search} unsaved={endedUnsaved?.what} signIn={endedUnsaved?.signIn} />;
  }

  if (!signedIn) {
    return (
      <DemoSignIn
        onSignIn={() => {
          saveSignedIn(true);
          setSignedIn(true);
        }}
      />
    );
  }

  // Screens that record who did something get the signed-in person (backend mode).
  const engagementForUser: EngagementConfig =
    dataMode === "backend" && user
      ? {
          ...engagement,
          signedInLogin: engagement.signedInLogin ?? user.email,
          signedInName: engagement.signedInName ?? user.firstName ?? user.email,
        }
      : engagement;

  const notesContext: NotesContextValue = {
    api: notesApi,
    counts: noteCounts,
    // The demo user writes the demo's notes; live, the server's user id and role decide Edit (author) and Delete
    // (author or org admin).
    me: dataMode === "fixture" ? { userId: DEMO_USER_ID, isAdmin: false } : { userId: user?.id ?? null, isAdmin: user?.role === "org_admin" },
    onChanged: () => {
      setNotesChanged((n) => n + 1);
      if (dataMode === "fixture") setDemoCommentsCopy([...demoCommentsSnapshot()]);
    },
  };
  const engagementArchived = engagements?.find((e) => e.id === engagement.engagementId)?.status === "archived";
  const signOffContext: SignOffContextValue = {
    states: signoffStates,
    unread: signoffsReadFor !== engagement.engagementId,
    // A provider admin reads only (403 on writes); an archived engagement takes no new sign-off.
    readOnly:
      signoffsArchived || engagementArchived ? "archived" : signoffsForbidden || (dataMode === "backend" && user?.role === "provider_admin") ? "staff" : null,
    post: (target, action, role) => postSignoff(engagement.engagementId, target, action, null, role),
    onState: (state) => {
      if (!stillOpen(engagement.engagementId)) return;
      setSignoffStates((cur) => new Map(cur).set(signoffKey(state), state));
      if (dataMode === "fixture") setDemoSignoffsCopy(demoSignoffsSnapshot());
    },
    refresh: () => setSignoffsNudge((n) => n + 1),
    onArchived: () => stillOpen(engagement.engagementId) && setSignoffsArchived(true),
    onEngagementGone: () => engagementGone(engagement.engagementId),
    onForbidden: () => setSignoffsForbidden(true),
  };

  const lostEditBanner = lostEdits.filter((l) => l.engagementId === null || l.engagementId === engagement.engagementId).map((lostEdit) => (
    <div className="s1-system-banner" role="alert" key={lostEdit.title}>
      <strong>{lostEdit.title}</strong>
      {lostEdit.message ? <span>{lostEdit.message} </span> : null}
      <button className="s1-button" type="button" onClick={() => setLostEdits((cur) => cur.filter((l) => l !== lostEdit))}>
        Dismiss
      </button>
    </div>
  ));

  /** The document open in the panel, or null. */
  function openDocumentPanel(): ReactNode {
    if (activeView.name !== "extraction") return null;
    const { documentId } = activeView;
    const item = evidenceView.find((e) => e.documentId === documentId);
    const format = evidenceItems.find((e) => e.documentId === documentId)?.format ?? "";
    const documentValues = reviewValuesView.filter((v) => v.documentId === documentId);
    const close = () => leaving(() => goBack({ name: "evidence" }));
    const walk = () => {
      const listed = documentOrders[shownView.name] ?? [];
      // A data point review's rows are all of its one line.
      const list = shownView.name === "schedule" ? listed.map((d) => ({ ...d, lineKey: shownView.lineKey })) : listed;
      const to = (step: -1 | 1) => neighbourOf(list, activeView.documentId, activeView.lineKey, step);
      const open = (d: ListedDocument | null | undefined) => (d ? () => openExtraction(d.documentId, undefined, undefined, d.lineKey) : null);
      const [previous, next] = [to(-1), to(1)];
      return previous === undefined ? undefined : { previous: open(previous), next: open(next) };
    };
    const fileName = item?.filename ?? "the document";
    const left: Left = (what, why = "") => {
      addLostEdit({ ...AFTER_LEAVING[what](fileName, why), engagementId: engagement.engagementId });
      // Another engagement is open: said there at once, without the file's name.
      if (what !== "changed" && !stillOpen(engagement.engagementId)) sayLastChangeLost(what === "unsure" ? SESSION_ENDED.unsure : undefined);
    };

    const correctValue = (value: ReviewValue, next: { value: string; unit: string }, reason: string | undefined, isOpen: () => boolean) =>
      saveDecision({
        field: { reviewToken: value.reviewToken },
        decision: "edited",
        reviewedValue: next.value,
        reviewedUnit: next.unit || null,
        reviewerNote: reason,
      }, { isOpen, left });

    /** Today's review of a document's values one by one, for a type that has no record; `line`: only that calculation line's records. */
    const fieldReview = (line: { label?: string; records: number[] } | null, onGuard: (guard: LeaveGuard | null) => void = setLeaveGuard, facts?: MethodologyFacts) => {
      const records = line?.records ?? null;
      const values = records ? documentValues.filter((v) => v.recordIndex == null || records.includes(v.recordIndex)) : documentValues;
      return (
        <TypedGuard key={`${activeView.documentId}:${activeView.valueId ?? ""}`} onGuard={onGuard} onLost={(why) => left("notSaved", why)}>
        {(onTyped, isOpen) => (
          <ExtractionReview
            onTyped={onTyped}
            facts={facts}
            factsDeepLinked={Boolean(activeView.field)}
            engagement={engagementForUser}
            values={values}
            onValuesChange={setReviewValues}
            key={`${activeView.documentId}:${activeView.valueId ?? ""}`}
            initialDocumentId={activeView.documentId}
            lineLabel={line?.label}
            typeItem={evidenceView.find((e) => e.documentId === activeView.documentId)}
            inSummaryBlock={inSummaryBlock(activeView.documentId)}
            onPlaceOnFacility={placeDocumentOnFacility}
            onOpenMethodology={() => onNavigate("methodology")}
            initialValueId={activeView.valueId}
            onSaveAsk={requests.saveAsk}
            asks={requests.asks}
            serverRecordsActor={dataMode === "backend"}
            reviewerName={dataMode === "backend" ? user?.firstName ?? user?.email : undefined}
            onPersistAdd={
              dataMode === "backend"
                ? async (base, entry) => {
                    try {
                      const { fieldName } = entry;
                      if (!fieldName) throw new Error("Choose what the value is.");
                      await saveSaid(() => postAddedValue(base.documentId, {
                        field_name: fieldName,
                        record_index: entry.newRecord ? "new" : (base.recordIndex ?? null),
                        value: entry.value,
                        ...(entry.unit ? { unit: entry.unit } : {}),
                        location: entry.place ?? null,
                        ...(entry.note?.trim() ? { note: entry.note.trim() } : {}),
                      }), { isOpen, left });
                    } catch (error) {
                      if (handleSessionEnded(error)) return;
                      throw new Error(error instanceof ApiError ? addedValueMessage(error) : error instanceof Error ? error.message : addedValueMessage(error));
                    }
                    await refreshBackendWorkspace();
                    setTreeNudge((n) => n + 1);
                  }
                : undefined
            }
            onPersistRemoveAdded={
              dataMode === "backend"
                ? async (value) => {
                    try {
                      const { addedDecisionId } = value;
                      if (addedDecisionId) await saveSaid(() => deleteAddedValue(value.documentId, addedDecisionId), { isOpen, left });
                    } catch (error) {
                      if (handleSessionEnded(error)) return;
                      throw new Error(addedValueMessage(error));
                    }
                    await refreshBackendWorkspace();
                    setTreeNudge((n) => n + 1);
                  }
                : undefined
            }
            highlightable={(id) => dataMode === "backend" && ["pdf", "image"].includes(evidenceItems.find((e) => e.documentId === id)?.format ?? "")}
            onValueAdded={(value, filled) => {
              // The document follows its new value: a field it was missing is found, and the
              // Evidence row's status and issue update with it.
              setEvidenceItems((cur) =>
                cur.map((item) =>
                  item.documentId !== value.documentId
                    ? item
                    : {
                        ...item,
                        fieldsExtracted: filled ? Math.min(item.fieldsExtracted + 1, item.fieldsExpectedDisplay ?? item.fieldsExpected) : item.fieldsExtracted,
                        missingFields: (item.missingFields ?? []).filter((f) => f.toLowerCase() !== value.whatItIs.toLowerCase()),
                      }
                )
              );
            }}
            onPersistAccept={
              dataMode === "backend"
                ? (value) => saveDecision({ field: { reviewToken: value.reviewToken }, decision: "accepted" }, { isOpen, left })
                : undefined
            }
            acceptAll={{
              // Where only one line's values show, it takes those alone.
              listedOnly: Boolean(line),
              preview: (documentId) => previewAcceptAll(engagement.engagementId, documentId),
              accept: (documentId, expectedCount, fieldKeys) =>
                saveSaid(() => countedSave(postAcceptAll(engagement.engagementId, documentId, expectedCount, fieldKeys)), {
                  isOpen,
                  left,
                  again: (error) => {
                    const busy = acceptAllCode(error) === "busy_try_again" && !acceptAllAgain.current.has(documentId);
                    if (busy) acceptAllAgain.current.add(documentId);
                    else acceptAllAgain.current.delete(documentId);
                    return busy;
                  },
                }).then((result) => {
                  acceptAllAgain.current.delete(documentId);
                  return result;
                }),
            }}
            onAcceptedAll={() => {
              setTreeNudge((n) => n + 1);
              setArrivalsNudge((n) => n + 1);
            }}
            onPersistReject={
              dataMode === "backend"
                ? (value, reason) => saveDecision({ field: { reviewToken: value.reviewToken }, decision: "rejected", reviewerNote: reason }, { isOpen, left })
                : undefined
            }
            onPersistCorrect={
              dataMode === "backend" ? (value, next, reason) => correctValue(value, next, reason, isOpen) : undefined
            }
            drawnWhole={(id) =>
              dataMode === "fixture" && reviewValuesView.some((v) => v.documentId === id)
            }
            renderPage={(documentId, span, onPickBox, marks, pick) => {
              const item = evidenceItems.find((e) => e.documentId === documentId);
              const format = item?.format ?? "";
              // Drawn as content: workbooks, CSVs, Word and plain-text files, emails (not TIFFs and other images).
              const asContent =
                ["xlsx", "csv", "docx"].includes(format) ||
                (format === "other" && /\.(txt|md|markdown|eml)$/i.test(item?.filename ?? ""));
              const demoValues =
                dataMode === "fixture" ? reviewValuesView.filter((v) => v.documentId === documentId) : [];
              return demoValues.length ? (
                // The demo's documents, drawn whole with every value highlighted in place.
                <DemoDocument
                  values={demoValues}
                  engagement={engagement}
                  selectedId={pick?.selectedId ?? null}
                  onPick={(ids) => pick?.onPickAmong(ids)}
                  onAddValue={pick?.onAddValue}
                  highlighting={pick?.highlighting}
                  onHighlightingChange={pick?.onHighlightingChange}
                />
              ) : dataMode === "backend" && ["pdf", "image"].includes(format) ? (
                // The uploaded page as an image, the value outlined where it was read.
                <BackendPageView
                  key={`${documentId}:${pick?.viewerKey ?? span?.page ?? 0}`}
                  documentId={documentId}
                  span={span}
                  openPage={pick?.openPage}
                  selectedMarkIds={pick?.selectedMarkIds}
                  pageNote={pick?.pageNote}
                  highlighting={pick?.highlighting}
                  onAddValue={pick?.onAddValue}
                  fields={pick?.fields}
                  marks={marks}
                  onPickMark={onPickBox ? (m) => m.span && onPickBox(m.span, m.id) : undefined}
                />
              ) : dataMode === "backend" && asContent ? (
                // A workbook, CSV or Word file drawn as its cells or lines, the value marked.
                // On the Methodology facts tab the picked fact is the one selected, not the value behind the tab.
                <>
                  {pick?.pageNote ? <p className="s1-mb-notlocated" role="status">{pick.pageNote}</p> : null}
                  <DocumentContentView
                    key={documentId}
                    documentId={documentId}
                    layout={format === "docx" || /\.eml$/i.test(item?.filename ?? "")}
                    marks={marks ?? []}
                    selectedId={pick?.selectedMarkIds ? pick.selectedMarkIds[0] ?? null : pick?.selectedId ?? null}
                    selectedIds={pick?.selectedMarkIds}
                    goTo={pick?.goTo}
                    place={pick?.place}
                    onPickAmong={pick?.onPickAmong}
                  />
                </>
              ) : null;
            }}
          />
        )}
        </TypedGuard>
      );
    };

    function body(): ReactNode {
      if (activeView.name !== "extraction") return null;
      // Opened from a reload or a link: wait for the workspace, then pick the value.
      if (!workspaceLoaded) return <ContainerStateSurface state="loading" label="Loading document" />;
      // Whether the document is in Block 1 decides whether it has values to accept, so nothing is offered until known.
      if (dataMode === "backend" && !placementsReady) {
        return placementsError ? (
          <div className="s1-system-banner" role="alert">
            <strong>Couldn&apos;t check where this document sits</strong>
            <span>{placementsError} </span>
            <button className="s1-button" type="button" onClick={() => setPlacementsRetry((n) => n + 1)}>
              Retry
            </button>
          </div>
        ) : (
          <ContainerStateSurface state="loading" label="Loading document" />
        );
      }
      if (STAGING_SCREENS && dataMode === "backend" && isSummaryView(documentId, activeView.field)) {
        return (
          <TypedGuard
            key={`${activeView.documentId}:${activeView.field ?? ""}:${activeView.entry ?? ""}:${activeView.page ?? ""}`}
            onGuard={setLeaveGuard}
            onLost={(why) => left("notSaved", why)}
          >
            {(onTyped) => (
              <SummaryDocumentReview
                onTyped={onTyped}
                engagementId={engagement.engagementId}
                documentId={activeView.documentId}
                at={{ fieldId: activeView.field, entry: activeView.entry, page: activeView.page }}
                onError={handleSessionEnded}
                onSave={(run, isOpen) => saveSaid(run, { isOpen, left })}
                renderViewer={(viewer) => {
                  const format = evidenceItems.find((e) => e.documentId === activeView.documentId)?.format;
                  return format === "pdf" || format === "image" ? (
                    <BackendPageView
                      key={viewer.viewerKey}
                      documentId={activeView.documentId}
                      span={viewer.span}
                      openPage={viewer.page}
                      marks={viewer.marks}
                      selectedMarkIds={viewer.selectedMarkIds}
                      pageNote={viewer.pageNote}
                      onPickMark={viewer.onPickMark}
                    />
                  ) : (
                    <>
                      {viewer.pageNote ? <p className="s1-mb-notlocated" role="status">{viewer.pageNote}</p> : null}
                      <DocumentContentView
                        key={activeView.documentId}
                        documentId={activeView.documentId}
                        marks={viewer.marks}
                        selectedId={viewer.selectedMarkIds[0] ?? null}
                        selectedIds={viewer.selectedMarkIds}
                        goTo={viewer.goTo}
                        place={viewer.place}
                        onPickAmong={(ids) => {
                          const mark = viewer.marks.find((m) => m.id === ids[0]);
                          if (mark) viewer.onPickMark(mark);
                        }}
                      />
                    </>
                  );
                }}
              />
            )}
          </TypedGuard>
        );
      }
      // A company summary document that also has reported values: its Methodology facts are a second tab.
      if (STAGING_SCREENS && dataMode === "backend" && (activeView.field || inSummaryBlock(documentId))) {
        return (
          <WithMethodologyFacts
            key={`${documentId}:${activeView.field ?? ""}:${activeView.entry ?? ""}:${activeView.page ?? ""}`}
            engagementId={engagement.engagementId}
            documentId={documentId}
            at={{ fieldId: activeView.field, entry: activeView.entry, page: activeView.page }}
            onError={handleSessionEnded}
            onSave={(run, isOpen) => saveSaid(run, { isOpen, left })}
          >
            {(facts) => fieldReview(null, setLeaveGuard, facts)}
          </WithMethodologyFacts>
        );
      }
      // The demo has no record routes: its documents keep the review of values one by one.
      if (dataMode !== "backend" || !documentValues.length) return fieldReview(null);
      return (
        <DocumentReview
          key={`${documentId}:${activeView.lineKey ?? ""}:${activeView.valueId ?? ""}`}
          engagementId={engagement.engagementId}
          file={{ documentId, format, filename: item?.filename ?? "" }}
          readings={documentValues}
          revision={`${item?.processingState ?? ""}|${Boolean(item?.reading)}|${documentValues[0].record[0]?.at ?? ""}`}
          valueId={activeView.valueId}
          readOnly={user?.role === "provider_admin" || engagementArchived || documentValues.every((v) => v.withdrawn)}
          lines={documentLines.get(documentId) ?? []}
          openedFrom={activeView.lineKey}
          fieldReview={fieldReview}
          notes={{
            typeItem: item,
            check: () => previewAcceptAll(engagement.engagementId, documentId),
            onChooseQuantity: async (value, basis, isOpen) => {
              await correctValue(value, { value: basis, unit: value.unit }, "", isOpen);
              setTreeNudge((n) => n + 1);
              await refreshBackendWorkspace();
            },
          }}
          onAddToRequest={item ? () => setRequestFor(item) : undefined}
          onGuard={setLeaveGuard}
          onChanged={(what) => {
            setTreeNudge((n) => n + 1);
            if (what === "saved") return;
            setArrivalsNudge((n) => n + 1);
            void refreshBackendWorkspace();
          }}
          onLeft={left}
          onSending={sending}
          onError={handleSessionEnded}
        />
      );
    }

    return (
      <DocumentPanel title={item?.filename ?? ""} documentId={documentId} onClose={close} walk={walk()}>
        {lostEditBanner}
        <OpenedSourceContext.Provider value={openedSource}>{body()}</OpenedSourceContext.Provider>
      </DocumentPanel>
    );
  }

  return (
    <NotesContext.Provider value={notesContext}>
    <SignOffContext.Provider value={signOffContext}>
    <SignerTeamContext.Provider value={engagement.engagementTeam ?? NO_TEAM}>
    <main className="s1-app">
      <AssignTaskProvider
        orgId={dataMode === "backend" ? (user?.orgId ?? null) : null}
        engagementId={engagement.engagementId || null}
      >
      <S1Chrome
        engagement={engagement}
        engagementLoading={dataMode === "backend" && !engagement.engagementId && demoState === "loading"}
        user={dataMode === "backend" ? user : undefined}
        onSignOut={dataMode === "backend" && user ? () => leaving(() => void signOut()) : undefined}
        current={navCurrent}
        documentOpen={activeView.name === "extraction"}
        methodologyData={methodologyActivity}
        onNavigate={onNavigate}
        onReset={dataMode === "fixture" ? resetDemo : undefined}
        onOpenActivity={() => {
          if (activityPage) {
            setActiveView({ name: "activity" });
            return;
          }
          setActivityOpen(true);
          void refreshEvidenceActivity();
        }}
        activityOpen={shownView.name === "activity"}
        navCounts={{ requests: awaitingReview }}
        assistant={assistantData ? { data: assistantData, onOpenDocument: openExtraction, onNavigate } : undefined}
        serverAssistant={
          dataMode === "backend" && engagement.engagementId
            ? {
                engagementId: engagement.engagementId,
                onOpenCitation: (citation) => {
                  if (citation.kind === "document" && citation.document_id) openExtraction(citation.document_id);
                  else onNavigate(CITATION_PAGE[citation.kind]);
                },
                onDraft: (draft) => {
                  setRequestDraft(draft);
                  onNavigate("requests");
                },
              }
            : undefined
        }
        onOpenGlossary={() =>
          setActiveView((current) =>
            current.name === "glossary" ? current : { name: "glossary", previous: current }
          )
        }
        glossaryOpen={activeView.name === "glossary"}
        // Top-bar search: the documents and facilities already loaded, in both modes.
        search={{ evidence: evidenceView, facilities: engagement.facilities, onOpenDocument: openExtraction }}
        // Backend mode: "Switch engagement" opens another engagement in place, on its Dashboard. The demo has one engagement.
        switcher={
          dataMode === "backend"
            ? {
                currentId: engagement.engagementId,
                load: () =>
                  listEngagements().then(
                    (items) => {
                      setEngagements(items);
                      return items.map((item) => ({ id: item.id, name: item.name }));
                    },
                    (error: unknown) => {
                      handleSessionEnded(error);
                      throw error;
                    }
                  ),
                onSelect: (id) =>
                  leaving(() => {
                    history.replaceView({ name: "dashboard" });
                    selectEngagement(id);
                  }),
              }
            : undefined
        }
      >
        {activeView.name === "extraction" ? null : lostEditBanner}
        {/* What a screen read, or has open, is one engagement's. Setup holds the engagement list and keeps its place. */}
        <Fragment key={shownView.name === "setup" ? "setup" : engagement.engagementId}>
        {(waitsForWorkspace || (shownView.name === "methodology" && !engagement.engagementId)) && workspaceStatus !== "ready" ? (
          <WorkspaceStateGate status={workspaceStatus} problem={backendError} onRetry={retryWorkspace} />
        ) : shownView.name === "dashboard" ? (
          <BackendDashboard
            // Read again after the user's own actions: a value decided or Accept all, a document added, moved or
            // set aside, a Setup save, a request change, an examination or a Methodology change.
            refreshKey={[
              arrivalsKey,
              evidenceSignature,
              Object.keys(documentDecisions).length,
              setupSave.savedAt?.toISOString() ?? "",
              requestsChanged,
              requests.asks.map((a) => `${a.id}:${a.state}`).join(","),
              Object.entries(verification.examinations).map(([k, e]) => `${k}:${e.examinationState}`).join(","),
              methodologyActivity.length,
              dataMode === "fixture" ? methodology.log.length : 0,
            ].join("|")}
            engagement={engagement}
            evidence={evidenceView}
            onOpen={openFromDashboard}
            onError={handleSessionEnded}
          />
        ) : shownView.name === "setup" ? (
          <SetupScreen
            engagement={engagement}
            onChange={changeEngagement}
            teamDirectory={teamDirectory}
            save={saveInfo()}
            readOnly={setupReadOnly}
            backend={dataMode === "backend"}
            picker={
              dataMode === "backend" && engagements !== null ? (
                <EngagementPicker
                  engagements={engagements.map((e) => ({ id: e.id, name: e.name, clientName: e.client_name }))}
                  selectedId={engagement.engagementId}
                  onSelect={selectEngagement}
                  onCreate={createAndSelectEngagement}
                                  />
              ) : undefined
            }
            inScopeFields={
              dataMode === "backend" ? inScopeFieldsFrom(dataPoints, engagement.outOfScopeDataPoints) : inScopeFields
            }
            onInScopeChange={
              dataMode === "backend"
                ? (fields) =>
                    changeEngagement({
                      ...engagement,
                      outOfScopeDataPoints: fields.filter((f) => !f.inScope).map((f) => f.methodologyFieldId),
                    })
                : setInScopeFields
            }
          />
        ) : shownView.name === "requests" || shownView.name === "coverage" ? (
          <EvidenceRequests
            engagement={engagementForUser}
            asks={requests.asks}
            coverage={dataMode === "backend" ? backendCoverage : { rules: coverageRules }}
            valuesToReview={
              dataMode === "backend" && valueTotals?.id !== engagement.engagementId
                ? 0
                : valueTotals?.totals?.toReview ?? reviewValuesView.filter((v) => !v.withdrawn && v.reviewState === "to_review" && !v.outsideRecord).length
            }
            onReview={() => openFirstReview()}
            onReviewRule={(rule) => openFirstReview(rule.awaitingDocumentIds)}
            treeApi={requestTreeApi}
            threadApi={requestThreadApi}
            myUserId={dataMode === "fixture" ? DEMO_USER_ID : (user?.id ?? null)}
            onTreeChanged={() => {
              setRequestsChanged((n) => n + 1);
              if (dataMode !== "fixture") return;
              setRequestLayouts((cur) => ({ ...cur, [engagement.engagementId]: demoRequestLayout() }));
              setRequestReplies({ ...demoRepliesSnapshot() });
            }}
            threads={threadsHere}
            onThreadsChange={(next) => setRequestThreads((cur) => ({ ...cur, [engagement.engagementId]: next }))}
            onReplyFileFiled={replyFileFiled}
            onSaveAsk={saveNewRequest}
            requestDraft={requestDraft}
            onRequestDraftOpened={() => setRequestDraft(null)}
            onSend={(ids, lineNumbers, message) => requests.sendAsks(ids, lineNumbers, message)}
            onResolve={resolveRequest}
            onWithdraw={requests.withdrawAsk}
            onEdit={requests.editAsk}
            onReopen={reopenRequest}
            onOpenSource={(ask) => ask.source.documentId && openExtraction(ask.source.documentId)}
            serverRecordsActor={dataMode === "backend"}
          />
        ) : shownView.name === "methodology" ? (
          <BackendMethodologyReview
            engagementId={engagement.engagementId}
            onOpenDocument={(documentId, at, place) => openExtraction(documentId, undefined, at, undefined, place)}
            onError={handleSessionEnded}
            onActivity={keepMethodologyActivity}
            facilities={{
              engagement,
              onChange: changeEngagement,
              gridRegions: dataMode === "backend" ? gridRegions : undefined,
              lookupZip: dataMode === "backend" ? lookupEgridZip : undefined,
              readOnly: setupReadOnly,
              settle: settleSaves,
              onRefused: () => setReadAgain((n) => n + 1),
              onAccepted: (done) => takeAcceptedList(engagement.engagementId, done),
              save: saveInfo(),
            }}
            followUp={{
              engagement: engagementForUser,
              asks: requests.asks,
              onSaveAsk: requests.saveAsk,
              onOpenRequests: () => setActiveView({ name: "requests" }),
              serverRecordsActor: dataMode === "backend",
            }}
          />
        ) : shownView.name === "results" ? (
          <BackendVerificationResults
            engagement={engagementForUser}
            store={verification}
            onSaveInputs={saveRecalculationInputs}
            // Backend: the finding's own PUT (a failure shows the usual "wasn't saved" banner). The demo keeps it locally.
            onSaveFinding={(finding) => (dataMode === "backend" ? workpaper.save("finding", finding.id, finding) : Promise.resolve())}
            onError={handleSessionEnded}
            saveProblem={backendError}
            onOpenDocument={openExtraction}
            focusLineKey={shownView.lineKey}
            focusBox={shownView.box}
            canDecide={dataMode !== "backend" || user?.role === "org_admin" || user?.role === "org_member"}
            onOpenEvidence={(key) => setActiveView(scheduleViewForLine(key))}
            onOpenEvidenceTree={() => setActiveView({ name: "evidence" })}
            onSaveAsk={requests.saveAsk}
            serverRecordsActor={dataMode === "backend"}
            revision={treeNudge}
          />
        ) : shownView.name === "output" ? (
          <BackendOutputScreen
            engagement={engagement}
            evidence={evidenceView}
            values={reviewValuesView}
            asks={requests.asks}
            valueTotals={
              dataMode !== "backend" ? undefined : valueTotals?.id === engagement.engagementId ? valueTotals.totals ?? undefined : null
            }
            findings={verification.findings}
            onError={handleSessionEnded}
          />
        ) : shownView.name === "evidence" ? (
          <EvidenceWorkspace
            engagement={engagementForUser}
            evidence={evidenceView}
            asks={requests.asks}
            onSaveAsk={requests.saveAsk}
            onEvidenceChange={changeEvidence}
            onOpenRequests={() => setActiveView({ name: "requests" })}
            auditIntents={auditIntents}
            onAuditIntent={addAuditIntent}
            demoState={demoState}
            onOpenExtraction={(documentId, lineKey) => openExtraction(documentId, undefined, undefined, lineKey)}
            onOpenMethodology={() => setActiveView({ name: "methodology" })}
            arrivals={arrivals}
            requestRows={requestRows}
            onDismissArrivals={dismissArrivalBanner}
            refreshKey={arrivalsKey}
            initialHeaderFilter={evidenceFilter}
            onInitialFilterUsed={() => setEvidenceFilter(null)}
            tree={
              STAGING_SCREENS
                ? {
                    openIds: evidenceTreeOpen,
                    facilityId: evidenceFacility,
                    onFacilityChange: setEvidenceFacility,
                    tab: evidenceTab,
                    onTabChange: setEvidenceTab,
                    onOpenIdsChange: setEvidenceTreeOpen,
                    onOpenSchedule: (lineKey) => setActiveView({ name: "schedule", lineKey }),
                    onMovePlacement: moveDocumentPlacement,
                    onPlaceOnFacility: placeDocumentOnFacility,
                    onFacilityList: setOfferedFacilities,
                    onDocumentOrder: orderEvidence,
                    onCreateLine: createLine,
                    onRenameLine: renameLine,
                    onDeleteLine: deleteLine,
                    onRenameFuel: renameFuel,
                    onDeleteFuel: deleteFuel,
                    rereads,
                    onRetryReread: (documentId, typeId, typeName) => {
                      movedRereads.current.add(documentId);
                      void rereadAs(documentId, typeId, typeName);
                    },
                    onCreateFolder: createFolder,
                    onRenameFolder: renameFolder,
                    onDeleteFolder: deleteFolder,
                    onError: handleSessionEnded,
                  }
                : undefined
            }
            onUploadFiles={(files) => {
              setUploadOpen(true);
              uploadFiles(files);
            }}
            onOpenUpload={() => setUploadOpen(true)}
            isUploading={isUploading}
            backendError={backendError}
            writesEnabled
            typeOptions={dataMode === "backend" ? Object.keys(BACKEND_TYPE_IDS) : undefined}
            qualityChecks={qualityChecks}
            serverRecordsActor={dataMode === "backend"}
          />
        ) : shownView.name === "schedule" ? (
          <SupportingSchedule
            engagementId={engagement.engagementId}
            engagement={engagementForUser}
            onSaveAsk={requests.saveAsk}
            serverRecordsActor={dataMode === "backend"}
            lineKey={shownView.lineKey}
            onBack={() => (activeView.name === "extraction" ? leaving(() => history.replaceView(behind ?? { name: "evidence" })) : goBack({ name: "evidence" }))}
            backLabel={backLabel}
            onOpenEvidence={() => leaving(() => setActiveView({ name: "evidence" }))}
            onMissing={() => {
              history.replaceView({ name: "evidence" });
              setBackendError({ title: "Couldn't open that data point review", message: "That data point review is no longer in this engagement." });
            }}
            readings={reviewValuesView}
            revision={treeNudge}
            onDocumentOrder={orderSchedule}
            onOpenDocument={(documentId, valueId) => openExtraction(documentId, valueId, undefined, shownView.lineKey)}
            onOpenCalculationLine={(key) => setActiveView(resultsViewForLine(key))}
            onError={handleSessionEnded}
          />
        ) : shownView.name === "activity" ? (
          activityPage && engagement.engagementId ? (
            <ActivityLogPage key={engagement.engagementId} api={activityLogApi} onEngagementGone={() => engagementGone(engagement.engagementId)} />
          ) : null
        ) : SHOW_NEW_GLOSSARY ? (
          <ReferenceGlossaryPage standard={engagement.assuranceStandard || ASSURANCE_STANDARD_OPTIONS[0]} />
        ) : (
          <GlossaryPage onBack={() => goBack(shownView.name === "glossary" ? shownView.previous : { name: "dashboard" })} />
        )}
        </Fragment>
        {uploadOpen ? (
          <UploadDialog
            setupWarning={uploadSetupWarning}
            onClose={() => setUploadOpen(false)}
            onUploadFiles={uploadFiles}
            onUploadSample={dataMode === "fixture" ? runSampleUpload : undefined}
            sampleFilename={
              dataMode === "fixture" && !evidenceItems.some((i) => i.documentId === DEMO_INVOICE_ID)
                ? DEMO_INVOICE_FILENAME
                : undefined
            }
            script={sampleScript}
            batch={dataMode === "backend" ? [] : sessionUploadItems}
            summaryLines={uploadSummary}
            unpackNote={unpackNote}
            onCancelUpload={dataMode === "backend" ? cancelUpload : undefined}
            onRetryFailed={dataMode === "backend" ? () => void retryFailedUploads() : undefined}
            tasks={dataMode === "backend" ? uploadTasks : undefined}
            items={dataMode === "backend" ? evidenceItems : undefined}
            batchProgress={batchProgress.view}
            batchNote={uploadNotice ?? (batchCreateFailed ? BATCH_NOT_CREATED : batchProgress.error)}
            onOpenDocument={(documentId) => {
              setUploadOpen(false);
              openExtraction(documentId);
            }}
            onOpenWorkspace={() => setActiveView({ name: "evidence" })}
          />
        ) : null}
        {activityOpen ? (
          <ActivityDrawer
            key={`activity:${engagement.engagementId}`} // never the page's own key: with one key for both, the old page stays
            api={activityApi}
            onClose={() => setActivityOpen(false)}
            onEngagementGone={() => {
              setActivityOpen(false);
              engagementGone(engagement.engagementId);
            }}
          />
        ) : null}
      </S1Chrome>
      {openDocumentPanel()}
      {requestFor ? (
        <AddToRequestsModal
          target={workspaceTarget(requestFor, engagement.reportingPeriod.start)}
          engagement={engagementForUser}
          serverRecordsActor={dataMode === "backend"}
          onCancel={() => setRequestFor(null)}
          onAdd={(draft) =>
            andThen(requests.saveAsk(draft), () => {
              setRequestFor(null);
              flash("Added to requests · not yet sent");
            })
          }
        />
      ) : null}
      {toast}
      </AssignTaskProvider>
    </main>
    </SignerTeamContext.Provider>
    </SignOffContext.Provider>
    </NotesContext.Provider>
  );
}

/** As the server words it (`facility_list.NOT_SAVED`). */
const FACILITIES_NOT_SAVED = "The facility list changed after you opened it, so your facility changes were not saved.";

/** Upload is never blocked, but without a period and facilities documents cannot be placed or checked against the year. */
export function setupGapWarning(config: EngagementConfig): string | null {
  const noPeriod = !config.reportingPeriod.start || !config.reportingPeriod.end;
  const noFacilities = config.facilities.length === 0;
  if (!noPeriod && !noFacilities) return null;
  if (!noFacilities) return "Add the reporting period first, so documents can be checked against the year.";
  return `${noPeriod ? "Add the reporting period, then upload" : "Upload"} the company's facility list${noPeriod ? " and" : ", then"} accept it on Methodology review.`;
}
