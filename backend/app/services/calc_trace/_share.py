"""The consolidated share as a trace input (BE-11b): it says where the share really comes from."""

from __future__ import annotations

from typing import Any

from backend.app.services.calc_trace.model import Side, SourceRef, TraceInput


def source_ref(line: dict[str, Any]) -> SourceRef:
    """The line's ``consolidated_share_source`` as a trace source: Methodology review's approach and entity, or the
    share typed in Setup. A line with no such source (an older caller) reads as Setup."""

    source = line.get("consolidated_share_source") or {}
    if source.get("kind") == "methodology":
        return SourceRef("methodology", field=str(source.get("field") or "consolidation_approach"),
                         label=f"{source.get('approach')}: {source.get('entity')}")
    if source.get("kind") == "none":
        return SourceRef("derived", label="No facility on this line: counted in full",
                         from_=["no facility on this line"])
    why = "" if source.get("approach") is None else (
        f" (the {source['approach']} entities do not decide this facility: {source.get('unresolved')})")
    return SourceRef("derived", field=str(source.get("field") or "settings.recalculation.consolidated_shares"),
                     label="Consolidated share set in Setup" + why,
                     from_=[str(source.get("field") or "settings.recalculation.consolidated_shares")])


def share_input(line: dict[str, Any]) -> TraceInput:
    share = float(line.get("consolidated_share_pct", 100.0))
    source = source_ref(line)
    return TraceInput(
        "share", "Consolidated share", "methodology" if source.kind == "methodology" else "reviewer_entered",
        symbol="share", recomputed=Side(share, "%", "accepted" if share != 100.0 else "derived", source))
