"""Unified What-if scenario constraints matching Rust `dd1-model/src/constraints.rs`."""

from __future__ import annotations

import json
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TorchStrategy = Literal["radiant", "dim", "torchless"]

_VALID_HEIRLOOM_TYPES: frozenset[str] = frozenset({"bust", "portrait", "deed", "crest"})
_MIN_AMORTIZATION_WEEKS: float = 8.0
_MAX_AMORTIZATION_WEEKS: float = 16.0
_TORCH_LEVELS: dict[str, float] = {
    "radiant": 85.0,
    "dim": 35.0,
    "torchless": 0.0,
}


def torch_level_for(strategy: TorchStrategy | None) -> float:
    """Return representative torch level (`85.0` / `35.0` / `0.0`), defaulting to radiant."""
    if strategy is None:
        return 85.0
    return _TORCH_LEVELS.get(strategy, 85.0)


class _ConstraintsBase(BaseModel):
    model_config = ConfigDict(extra="ignore")


class HypotheticalExchange(_ConstraintsBase):
    """Hypothetical heirloom exchange forced during a What-if simulation (`z_{e,0} >= count`)."""

    from_type: str = ""
    to_type: str = ""
    count: int = 0


class ScenarioConstraints(_ConstraintsBase):
    """Unified What-if scenario constraints shared across Rust, Python, and Web."""

    pin_quest_index: int | None = None
    pin_heroes: list[int] = Field(default_factory=list)
    ban_heroes: list[int] = Field(default_factory=list)
    keep_heroes: list[int] = Field(default_factory=list)
    torch_strategy: TorchStrategy | None = None
    gold_reserve_floor: int | None = None
    pin_actions: list[str] = Field(default_factory=list)
    ban_actions: list[str] = Field(default_factory=list)
    hypothetical_exchanges: list[HypotheticalExchange] = Field(default_factory=list)
    amortization_weeks: float | None = None
    skip_town_spending: bool = False

    def is_empty(self) -> bool:
        """Return True when no What-if constraint is active."""
        return (
            self.pin_quest_index is None
            and not self.pin_heroes
            and not self.ban_heroes
            and not self.keep_heroes
            and self.torch_strategy is None
            and self.gold_reserve_floor is None
            and not self.pin_actions
            and not self.ban_actions
            and not self.hypothetical_exchanges
            and self.amortization_weeks is None
            and not self.skip_town_spending
        )

    def normalized(self) -> ScenarioConstraints:
        """Return a canonically sorted and deduplicated copy for deterministic hashing."""
        exchanges = sorted(
            {
                (ex.from_type.strip(), ex.to_type.strip(), int(ex.count))
                for ex in self.hypothetical_exchanges
            }
        )
        return ScenarioConstraints(
            pin_quest_index=self.pin_quest_index,
            pin_heroes=sorted(set(self.pin_heroes)),
            ban_heroes=sorted(set(self.ban_heroes)),
            keep_heroes=sorted(set(self.keep_heroes)),
            torch_strategy=self.torch_strategy,
            gold_reserve_floor=self.gold_reserve_floor,
            pin_actions=sorted({s.strip() for s in self.pin_actions}),
            ban_actions=sorted({s.strip() for s in self.ban_actions}),
            hypothetical_exchanges=[
                HypotheticalExchange(from_type=f, to_type=t, count=c)
                for f, t, c in exchanges
            ],
            amortization_weeks=self.amortization_weeks,
            skip_town_spending=bool(self.skip_town_spending),
        )

    def canonical_json(self) -> str:
        """Serialize normalized constraints to stable compact JSON for plan_id hashing."""
        return json.dumps(
            self.normalized().model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def validate_static(self) -> None:
        """Run static conflict checks matching Rust `ScenarioConstraints::validate`."""
        norm = self.normalized()
        if len(norm.pin_heroes) > 4:
            raise ValueError("锁定出征英雄不能超过 4 名")
        banned = set(norm.ban_heroes)
        for guid in norm.pin_heroes:
            if guid in banned:
                raise ValueError(f"英雄 #{guid} 不能同时锁定出征和排除出征")
        if any(not a for a in norm.pin_actions) or any(not a for a in norm.ban_actions):
            raise ValueError("城镇动作 ID 不能为空")
        banned_act = set(norm.ban_actions)
        for act in norm.pin_actions:
            if act in banned_act:
                raise ValueError(f"城镇动作 {act} 不能同时强制执行和禁止执行")
        _validate_exchanges(norm.hypothetical_exchanges)
        if norm.gold_reserve_floor is not None and norm.gold_reserve_floor < 0:
            raise ValueError("备用金下限 gold_reserve_floor 不能为负数")
        if norm.amortization_weeks is not None:
            w = float(norm.amortization_weeks)
            if not math.isfinite(w) or not (_MIN_AMORTIZATION_WEEKS <= w <= _MAX_AMORTIZATION_WEEKS):
                raise ValueError("折旧窗口 amortization_weeks 须在 8 到 16 周之间")


def _validate_exchanges(exchanges: list[HypotheticalExchange]) -> None:
    for ex in exchanges:
        if ex.count <= 0:
            raise ValueError("模拟传家宝兑换次数必须大于 0")
        if ex.from_type not in _VALID_HEIRLOOM_TYPES or ex.to_type not in _VALID_HEIRLOOM_TYPES:
            raise ValueError(f"不支持的传家宝兑换类型：{ex.from_type} -> {ex.to_type}")
        if ex.from_type == ex.to_type:
            raise ValueError(f"传家宝兑换源与目标不能相同：{ex.from_type}")
