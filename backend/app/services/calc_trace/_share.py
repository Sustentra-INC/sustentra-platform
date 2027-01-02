"""The consolidated share as a trace input (BE-11b): it says where the share really comes from."""

from __future__ import annotations

from typing import Any

from backend.app.services.calc_trace.model import Side, SourceRef, TraceInput


def source_ref(line: dict[str, Any]) -> SourceRef:
    """The line's ``consolidated_share_source`` as a trace source: Methodology review's approach (control: 100; Equity
    Share: the facility's entered share), or 100 while no approach is accepted. A line with no such source (an older
    caller) reads as that default."""

    source = line.get("consolidated_share_source") or {}
    if source.get("kind") == "methodology":
        label = (f"{source.get('approach')}: every facility in the boundary counts in full"
                 if source.get("basis") == "control" else f"{source.get('approach')}: the share entered for this facility")
        return SourceRef("methodology", field=str(source.get("field") or "consolidation_approach"), label=label)
    if source.get("kind") == "excluded_site":
        return SourceRef("methodology", field=str(source.get("field")),
                         label="Regions or specific facilities excluded from organizational boundary")
    if source.get("kind") == "per_bill":
        return SourceRef("methodology", field=str(source.get("field") or "consolidation_approach"),
                         label=f"{source.get('approach')}: each record at its own facility's share")
    if source.get("kind") == "none":
        return SourceRef("derived", label="No facility on this line: counted in full",
                         from_=["no facility on this line"])
    if source.get("kind") == "unmapped":
        return SourceRef("derived", field="consolidation_approach",
                         label=f"{source.get('approach')}: no share entered for this facility",
                         from_=["consolidation_approach"])
    return SourceRef("derived", field="consolidation_approach",
                     label="No consolidation approach accepted yet: counted in full",
                     from_=["consolidation_approach"])


def company_share(line: dict[str, Any]) -> float:
    """The share the company's side is run at: the line's, but for bills of sites left out, which never lower it."""

    return float(line.get("company_share_pct", line.get("consolidated_share_pct", 100.0)))


def share_input(line: dict[str, Any]) -> TraceInput:
    share = float(line.get("consolidated_share_pct", 100.0))
    source = source_ref(line)
    return TraceInput(
        "share", "Consolidated share", "methodology" if source.kind == "methodology" else "reviewer_entered",
        symbol="share", recomputed=Side(share, "%", "accepted" if share != 100.0 else "derived", source))
