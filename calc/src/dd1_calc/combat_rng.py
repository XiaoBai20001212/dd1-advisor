"""Stateless channel-hashed RNG, orthogonal Latin-square schedules, and fast CRN draw tables."""

from __future__ import annotations

import itertools
import math
import random
from typing import Any

import numpy as np

_INV_U32: float = 2.3283064365386963e-10
_MASK32: int = 0xFFFFFFFF

# Independent CRN channels ensuring zero cross-channel phase coupling or desync.
CH_SCOUT: int = 1
CH_GROUP: int = 2
CH_PSURP: int = 3
CH_MSURP: int = 4
CH_HALL: int = 5
CH_TRAP_TRIG: int = 6
CH_TRAP_HERO: int = 7
CH_TRAP_ROLL: int = 8
CH_AMBUSH: int = 9
CH_AMBUSH_GRP: int = 10
CH_BATTLE: int = 11
CH_AMBUSH_BATTLE: int = 12
CH_AFFLICT: int = 13
CH_DEATHBLOW: int = 14
CH_HALL_HERO: int = 15

# Pure math caches keyed strictly by deterministic integer parameters (never id(gamedata)).
_DRAW_TABLE_CACHE: dict[tuple[int, int, int, int], tuple[Any, Any]] = {}
_MACRO_CH_CACHE: dict[tuple[int, int, int, int, int, bool], tuple[Any, ...]] = {}


def mix32(x: int) -> int:
    """Full-avalanche 32-bit Murmur3/SplitMix32 finalizer."""
    x &= _MASK32
    x ^= x >> 16
    x = (x * 0x7FEB352D) & _MASK32
    x ^= x >> 15
    x = (x * 0x846CA68B) & _MASK32
    x ^= x >> 16
    return x


def hash_u32(seed: int, channel: int, trial: int, step: int = 0) -> int:
    """Stateless 32-bit hash isolated strictly by (seed, channel, trial, step)."""
    h = mix32((seed & _MASK32) ^ ((channel * 0x9E3779B1) & _MASK32))
    h = mix32(h ^ ((trial * 0x85EBCA6B) & _MASK32))
    return mix32(h ^ ((step * 0xC2B2AE35) & _MASK32))


def hash_unit(seed: int, channel: int, trial: int, step: int = 0) -> float:
    """Map stateless (seed, channel, trial, step) hash uniformly to [0.0, 1.0)."""
    return hash_u32(seed, channel, trial, step) * _INV_U32


def stratified_antithetic_channel(
    seed: int, channel: int, step: int, n_trials: int
) -> tuple[float, ...]:
    """Generate n_trials exact U(0,1) draws with stratified antithetic pairs (2k, 2k+1)."""
    n = max(1, int(n_trials))
    if n == 1:
        return (hash_unit(seed, channel, 0, step),)
    half = n // 2
    order = list(range(half))
    h = mix32(
        (seed & _MASK32)
        ^ ((channel * 0x9E3779B1) & _MASK32)
        ^ ((step * 0x85EBCA6B) & _MASK32)
    )
    for i in range(half - 1, 0, -1):
        h = mix32(h + 0x9E3779B9)
        j = h % (i + 1)
        order[i], order[j] = order[j], order[i]

    out = [0.0] * n
    inv_n = 1.0 / n
    for k, stratum in enumerate(order):
        h = mix32(h + 0x7FEB352D)
        u = (stratum + (h * _INV_U32)) * inv_n
        comp = 1.0 - u
        if comp >= 1.0:
            comp = 0.999999999
        h = mix32(h + 0x846CA68B)
        if h & 1:
            out[2 * k], out[2 * k + 1] = u, comp
        else:
            out[2 * k], out[2 * k + 1] = comp, u
    if n & 1:
        out[-1] = hash_unit(seed, channel, n - 1, step)
    return tuple(out)


def stratified_pair_groups(
    seed: int, channel: int, step: int, n_pairs: int, n_groups: int
) -> tuple[int, ...]:
    """Return n_pairs balanced, uniformly permuted group indices for antithetic pairs."""
    if n_pairs <= 0 or n_groups <= 1:
        return (0,) * max(0, n_pairs)
    h = mix32(
        (seed & _MASK32)
        ^ ((channel * 0x9E3779B1) & _MASK32)
        ^ ((step * 0x85EBCA6B) & _MASK32)
    )
    offset = h % n_groups
    out = [(i + offset) % n_groups for i in range(n_pairs)]
    for i in range(n_pairs - 1, 0, -1):
        h = mix32(h + 0x9E3779B9)
        j = h % (i + 1)
        out[i], out[j] = out[j], out[i]
    return tuple(out)


def _perm_seq(h: int, n: int) -> tuple[list[int], int]:
    arr = list(range(n))
    for i in range(n - 1, 0, -1):
        h = mix32(h + 0x9E3779B9)
        j = h % (i + 1)
        arr[i], arr[j] = arr[j], arr[i]
    return arr, h


def stratified_expedition_groups(
    seed: int, channel: int, battles: int, n_pairs: int, n_groups: int
) -> tuple[tuple[int, ...], ...]:
    """Build orthogonal Latin-stratified group schedule [bi][pair_k] with balanced rows and columns."""
    if battles <= 0:
        return ()
    if n_pairs <= 0 or n_groups <= 1:
        return tuple((0,) * max(0, n_pairs) for _ in range(battles))
    cols: list[tuple[int, ...]] = []
    n_blocks = (battles + n_groups - 1) // n_groups
    full_perms = list(itertools.permutations(range(n_groups))) if (n_groups <= 4 and n_pairs % math.factorial(n_groups) == 0) else []
    for blk in range(n_blocks):
        take = min(n_groups, battles - blk * n_groups)
        h = mix32((seed & _MASK32) ^ ((channel * 0x9E3779B1) & _MASK32) ^ ((blk * 0x85EBCA6B) & _MASK32))
        rows: list[tuple[int, ...]] = []
        if full_perms:
            while len(rows) < n_pairs:
                chunk = full_perms.copy()
                for i in range(len(chunk) - 1, 0, -1):
                    h = mix32(h + 0x9E3779B9)
                    j = h % (i + 1)
                    chunk[i], chunk[j] = chunk[j], chunk[i]
                rows.extend(chunk)
        else:
            # Stack exact G x G random Latin squares so every G-pair block is doubly balanced.
            while len(rows) < n_pairs:
                r_p, h = _perm_seq(h, n_groups)
                c_p, h = _perm_seq(h, n_groups)
                s_p, h = _perm_seq(h, n_groups)
                for r in r_p:
                    rows.append(tuple(s_p[(r + c) % n_groups] for c in c_p))
            rows = rows[:n_pairs]
            for i in range(n_pairs - 1, 0, -1):
                h = mix32(h + 0x7FEB352D)
                j = h % (i + 1)
                rows[i], rows[j] = rows[j], rows[i]
        for c in range(take):
            cols.append(tuple(rows[k][c] for k in range(n_pairs)))
    return tuple(cols)


def build_expedition_channels(
    q_seed: int, battles: int, tot_cor: int, n_grps: int, trials: int, has_camp: bool
) -> tuple[Any, ...]:
    """Build and cache shared LHS macro channels with Latin hero routing and stratified resolve/DD."""
    key = (q_seed & _MASK32, battles, tot_cor, n_grps, trials, has_camp)
    cached = _MACRO_CH_CACHE.get(key)
    if cached is not None:
        return cached
    n_pairs = (trials + 1) // 2
    # Orthogonal 4-way Latin squares for hallway & trap hero selection (exact balance across pairs & steps).
    hh_cols = stratified_expedition_groups(q_seed, CH_HALL_HERO, tot_cor * 4, n_pairs, 4)
    th_cols = stratified_expedition_groups(q_seed, CH_TRAP_HERO, tot_cor, n_pairs, 4)
    hall_h = tuple(tuple(hh_cols[s][k] for s in range(tot_cor * 4)) for k in range(n_pairs))
    trap_h = tuple(tuple(th_cols[s][k] for s in range(tot_cor)) for k in range(n_pairs))
    aff_ch = tuple(stratified_antithetic_channel(q_seed, CH_AFFLICT, hi, trials) for hi in range(4))
    db_ch = tuple(stratified_antithetic_channel(q_seed, CH_DEATHBLOW, hi, trials) for hi in range(4))
    res = (
        tuple(stratified_antithetic_channel(q_seed, CH_SCOUT, bi, trials) for bi in range(battles)),
        stratified_expedition_groups(q_seed, CH_GROUP, battles, n_pairs, n_grps),
        tuple(stratified_antithetic_channel(q_seed, CH_PSURP, bi, trials) for bi in range(battles)),
        tuple(stratified_antithetic_channel(q_seed, CH_MSURP, bi, trials) for bi in range(battles)),
        stratified_antithetic_channel(q_seed, CH_AMBUSH, 0, trials) if has_camp else (),
        stratified_pair_groups(q_seed, CH_AMBUSH_GRP, 0, n_pairs, n_grps) if has_camp else (),
        tuple(stratified_antithetic_channel(q_seed, CH_HALL, ci, trials) for ci in range(tot_cor)),
        tuple(stratified_antithetic_channel(q_seed, CH_TRAP_TRIG, ci, trials) for ci in range(tot_cor)),
        tuple(stratified_antithetic_channel(q_seed, CH_TRAP_ROLL, ci, trials) for ci in range(tot_cor)),
        hall_h,
        trap_h,
        aff_ch,
        db_ch,
    )
    if len(_MACRO_CH_CACHE) >= 32:
        _MACRO_CH_CACHE.clear()
    _MACRO_CH_CACHE[key] = res
    return res


def build_battle_draw_table(
    seed: int, n_pairs: int, n_slots: int, draws_per_round: int = 48
) -> tuple[Any, Any]:
    """Build cached twin round-aligned U(0,1) draw tables (even, odd=1-u) with R1-R2 LHS."""
    key = (seed & _MASK32, n_pairs, n_slots, draws_per_round)
    cached = _DRAW_TABLE_CACHE.get(key)
    if cached is not None:
        return cached
    rng = np.random.default_rng(hash_u32(seed, CH_BATTLE, 0, n_slots))
    ev_arr = rng.random((n_pairs, n_slots, 7, draws_per_round))
    od_arr = np.where(ev_arr > 1e-9, 1.0 - ev_arr, 0.999999999)
    if n_pairs > 1:
        for si in range(n_slots):
            for r_i in (1, 2):
                idx = np.argsort(rng.random((n_pairs, 12)), axis=0)
                u = (idx + rng.random((n_pairs, 12))) * (0.5 / n_pairs)
                comp = np.where(u > 1e-9, 1.0 - u, 0.999999999)
                flip = rng.random((n_pairs, 12)) < 0.5
                ev_arr[:, si, r_i, :12] = np.where(flip, u, comp)
                od_arr[:, si, r_i, :12] = np.where(flip, comp, u)
    res = (ev_arr.tolist(), od_arr.tolist())
    if len(_DRAW_TABLE_CACHE) >= 24:
        _DRAW_TABLE_CACHE.clear()
    _DRAW_TABLE_CACHE[key] = res
    return res


class SliceShuffleRng:
    """Ultra-thin RNG adapter backed by a C cycle.__next__ for shuffle/fallback."""

    __slots__ = ("random", "_fb")

    def __init__(self, rf: object, fb: random.Random) -> None:
        self.random = rf
        self._fb = fb

    def shuffle(self, seq: list[int]) -> None:
        rf = self.random
        for i in range(len(seq) - 1, 0, -1):
            u = rf()  # type: ignore[operator]
            j = int(u * (i + 1))
            seq[i], seq[j] = seq[j], seq[i]
