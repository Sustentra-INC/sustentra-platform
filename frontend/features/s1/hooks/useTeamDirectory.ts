"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiError } from "../../../lib/api";
import { bulkInvite, listMembers, type OrgMember } from "../../admin/orgApi";
import type { TeamDirectory } from "../components/TeamMemberPicker";

const FAILED: Record<string, string> = {
  already_member: "That person is already in your organization.",
  seat_limit: "No seats left. Ask an org admin to remove someone or your provider for more seats.",
  invalid: "That is not a valid email address.",
};

/** How long typing in the search waits before asking the server again. */
const SEARCH_DELAY_MS = 250;

/**
 * The org's people for the Setup team picker (GET /orgs/{org_id}/members, searched with `q`). Undefined when there
 * is no org to read. When the directory can't be read, `error` says so and Setup falls back to typing a member in.
 */
export function useTeamDirectory(
  orgId: string | null | undefined,
  role: "provider_admin" | "org_admin" | "org_member" | undefined,
): TeamDirectory | undefined {
  const [state, setState] = useState<{ orgName: string; members: OrgMember[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [reads, setReads] = useState(0);
  const latest = useRef(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);

  useEffect(() => {
    if (!orgId) return;
    const call = ++latest.current;
    const timer = window.setTimeout(
      () => {
        listMembers(orgId, query)
          .then((res) => {
            if (call !== latest.current) return;
            setState({ orgName: res.org_name, members: res.items });
            setError(null);
          })
          .catch(() => {
            if (call !== latest.current) return;
            // Only a failed first read falls back to typing members in; a failed search keeps the list it had.
            setError((e) => e ?? "Couldn't load your company's people. Add members by name for now.");
          });
      },
      query ? SEARCH_DELAY_MS : 0,
    );
    return () => window.clearTimeout(timer);
  }, [orgId, query, reads]);

  const canInvite = role === "org_admin";
  return useMemo(() => {
    if (!orgId) return undefined;
    return {
      orgName: state?.orgName ?? "",
      members: state?.members ?? [],
      error: state ? null : error,
      search: setQuery,
      reload,
      canInvite,
      invite: async (email: string) => {
        try {
          const res = await bulkInvite(orgId, [email], "org_member");
          const result = res.results[0];
          if (result?.status !== "invited") throw new Error(FAILED[result?.status ?? ""] ?? "Could not send the invitation.");
        } catch (err) {
          if (err instanceof ApiError) throw new Error(err.detail);
          throw err;
        }
        setState((s) =>
          s ? { ...s, members: [...s.members, { id: `invited:${email}`, email, name: "", status: "invited" }] } : s,
        );
      },
    };
  }, [orgId, state, error, canInvite, reload]);
}
