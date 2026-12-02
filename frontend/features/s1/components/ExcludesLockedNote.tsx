import { EXCLUDES_LOCKED } from "../utils/lockedCategories";

/** "Excludes categories not in scope": a figure that leaves out locked categories, their names in the tooltip. */
export function ExcludesLockedNote({ names }: { names?: string[] }) {
  if (!names?.length) return null;
  return (
    <span className="s1-muted s1-locked-note" title={names.join(", ")}>
      {EXCLUDES_LOCKED}
    </span>
  );
}
