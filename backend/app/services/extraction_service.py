from __future__ import annotations

import copy
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_candidate_service import ExtractionCandidateService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.refrigerant_extractor import RefrigerantServiceExtractor
from backend.app.services.reported_totals import ReportedTotalsExtractor
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.thermal_extractor import ThermalExtractor


AI_MAY_READ = "halt_ai_may_read"


class ExtractionService:
    """Orchestrates extraction target planning and candidate generation."""

    def __init__(
        self,
        target_service: ExtractionTargetService | None = None,
        candidate_service: ExtractionCandidateService | None = None,
        stationary_extractor: StationaryCombustionExtractor | None = None,
        mobile_extractor: MobileCombustionExtractor | None = None,
        electricity_extractor: ElectricityExtractor | None = None,
        refrigerant_extractor: RefrigerantServiceExtractor | None = None,
        thermal_extractor: ThermalExtractor | None = None,
        reported_extractor: ReportedTotalsExtractor | None = None,
    ) -> None:
        self._target_service = target_service
        self._candidate_service = candidate_service or ExtractionCandidateService()
        self._stationary_extractor = stationary_extractor or StationaryCombustionExtractor()
        self._mobile_extractor = mobile_extractor or MobileCombustionExtractor()
        self._electricity_extractor = electricity_extractor or ElectricityExtractor()
        self._refrigerant_extractor = refrigerant_extractor or RefrigerantServiceExtractor()
        self._thermal_extractor = thermal_extractor or ThermalExtractor()
        self._reported_extractor = reported_extractor or ReportedTotalsExtractor()

    def extract(self, payload: dict) -> dict:
        """Generate extraction candidates from parser_output + targets (PR6).

        Expects ``payload`` with ``parser_output`` and ``extraction_targets``.
        ``evidence_id`` is optional. Raises ``ValueError`` if required keys are
        missing. Does not read ``.env`` or call any external service.
        """

        if not isinstance(payload, dict):
            raise ValueError("extract payload must be a dictionary.")
        if "parser_output" not in payload or "extraction_targets" not in payload:
            raise ValueError(
                "extract payload requires 'parser_output' and 'extraction_targets'."
            )

        parser_output = payload["parser_output"]
        extraction_targets = payload["extraction_targets"]
        evidence_id = str(payload.get("evidence_id") or "evidence-unknown")

        # EXT-001 / EXT-002: Scope 1 fuel types, refrigerant service records and Scope 2
        # purchased electricity have layout-aware extractors (records, units, halts).
        fuel_extractor = next(
            (
                e
                for e in (self._stationary_extractor, self._mobile_extractor, self._electricity_extractor,
                          self._refrigerant_extractor, self._thermal_extractor, self._reported_extractor)
                if e.handles(extraction_targets)
            ),
            None,
        )
        if fuel_extractor is not None:
            if payload.get("first_reading_only") and isinstance(fuel_extractor, StationaryCombustionExtractor):
                fuel_extractor = copy.copy(fuel_extractor)  # shared between requests: the switch is on a copy
                fuel_extractor.first_reading_only = True
            outcome = fuel_extractor.extract(parser_output, extraction_targets, evidence_id)
            result = {
                "evidence_id": evidence_id,
                "document_id": parser_output.get("document_id"),
                "candidate_count": len(outcome.candidates),
                "items": outcome.candidates,
                "record_count": outcome.records,
            }
            if outcome.notes:
                result["notes"] = list(outcome.notes)  # plain warnings for the reviewer (the pipeline shows them)
            if outcome.halt_reason is not None:
                result["halt_reason"] = outcome.halt_reason
                if getattr(outcome, "ai_may_read", False):
                    result[AI_MAY_READ] = True  # an unknown layout: AI-first may read it (the pipeline removes this)
            return result

        candidates = self._candidate_service.generate_candidates(
            parser_output=parser_output,
            extraction_targets=extraction_targets,
            evidence_id=evidence_id,
        )

        return {
            "evidence_id": evidence_id,
            "document_id": parser_output.get("document_id"),
            "candidate_count": len(candidates),
            "items": candidates,
        }

    def extract_for_classification_result(
        self,
        parser_output: dict,
        classification_result: dict,
        evidence_id: str,
    ) -> dict:
        """Plan targets from a classification result, then generate candidates.

        Pure orchestration: it does not call the parser or classifier itself.
        """

        targets = self.plan_targets(classification_result)
        return self.extract(
            {
                "parser_output": parser_output,
                "extraction_targets": targets,
                "evidence_id": evidence_id,
            }
        )

    def plan_targets(self, classification_result: dict) -> list[dict]:
        """Return extraction targets for a classification result (PR5).

        Delegates to ``ExtractionTargetService``. This only plans which fields to
        attempt; it does not read ``parser_output`` or extract any values.
        """

        if self._target_service is None:
            self._target_service = ExtractionTargetService()
        return self._target_service.get_targets_for_classification_result(classification_result)
