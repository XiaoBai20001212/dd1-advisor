"""Top-level deterministic 3-step calculation pipeline coordinating all dd1_calc modules."""

from __future__ import annotations

from datetime import datetime
import hashlib
import os

from dd1_calc.econ_solver import build_economic_problem_from_snapshot, solve_economy
from dd1_calc.gamedata import GameData, load_gamedata
from dd1_calc.hamlet import build_hamlet_and_budget
from dd1_calc.models import SCHEMA_VERSION, CalcRequest, CalcResponse, WarningItem
from dd1_calc.optimizer import finalize_recommendations, optimize_route_candidates
from dd1_calc.quirk_highlights import build_hero_quirk_highlights
from dd1_calc.v2_warnings import merge_structured_warnings


def _deterministic_plan_id(req: CalcRequest, gamedata: GameData) -> str:
    norm_constraints = req.constraints.normalized() if req.constraints is not None else None
    constraints_part = (
        norm_constraints.canonical_json()
        if (norm_constraints is not None and not norm_constraints.is_empty())
        else ""
    )
    payload = (
        f"{req.schema_version}:{req.seed}:{req.risk_mode}:{req.snapshot.week}:"
        f"{gamedata.game_fingerprint}:{constraints_part}"
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
    return f"w{req.snapshot.week}-{digest}"


def _current_timestamp() -> str:
    env_ts = os.environ.get("DD1_CALC_TIMESTAMP", "").strip()
    if env_ts:
        return env_ts
    return datetime.now().astimezone().isoformat(timespec="seconds")


def run_calculation(
    req: CalcRequest,
    gamedata: GameData | None = None,
    gamedata_warnings: list[str] | None = None,
) -> CalcResponse:
    """Execute 3-step deterministic pipeline: Top-K -> CRN Pareto -> Unified H=3 Economic CP-SAT."""
    norm_constraints = req.constraints.normalized() if req.constraints is not None else None
    if norm_constraints is not None:
        norm_constraints.validate_static()

    if gamedata is None:
        gamedata, gd_warnings = load_gamedata(req.gamedata_path)
    else:
        gd_warnings = list(gamedata_warnings or ())

    source_warnings: list[WarningItem] = [
        WarningItem(severity="warn", code="GAMEDATA_FALLBACK", message=msg)
        for msg in gd_warnings
    ]

    # Step 1 & Step 2: Top-K parties (pin_quest_index short-circuit) + CRN 165-AI sim + Pareto 6-12
    bundles, failed_boss, econ_routes, opt_warnings = optimize_route_candidates(
        req.snapshot, gamedata, req.risk_mode, req.seed, constraints=norm_constraints
    )
    source_warnings.extend(opt_warnings)

    # Step 3: Multi-week unified economic CP-SAT binding r* to Rank #1, BudgetSummary & Checklist
    econ_problem = build_economic_problem_from_snapshot(
        req.snapshot, gamedata, econ_routes, constraints=norm_constraints
    )
    econ_result = solve_economy(
        econ_problem,
        gamedata.heirloom_exchanges,
        risk_mode=req.risk_mode,
        constraints=norm_constraints,
    )
    source_warnings.extend(econ_result.warnings)

    recommendations, rec_warnings = finalize_recommendations(
        econ_result.selected_route_id,
        bundles,
        failed_boss,
        econ_result,
        gamedata,
        req.risk_mode,
    )
    source_warnings.extend(rec_warnings)

    hamlet_advice, budget_summary, checklist, hamlet_warnings = build_hamlet_and_budget(
        req.snapshot,
        req.history,
        recommendations,
        gamedata,
        constraints=norm_constraints,
        econ_problem=econ_problem,
        econ_result=econ_result,
    )
    source_warnings.extend(hamlet_warnings)

    quirk_highlights = build_hero_quirk_highlights(req.snapshot, gamedata)
    structured_warnings = merge_structured_warnings(
        source_warnings, req.snapshot, recommendations, gamedata
    )

    return CalcResponse(
        schema_version=SCHEMA_VERSION,
        week=req.snapshot.week,
        plan_id=_deterministic_plan_id(req, gamedata),
        generated_at=_current_timestamp(),
        budget_summary=budget_summary,
        checklist=checklist,
        quest_recommendations=recommendations,
        hamlet_advice=hamlet_advice,
        hero_quirk_highlights=quirk_highlights,
        warnings=structured_warnings,
    )
