# dd1-advisor

[简体中文](README.md) | English

A 100% read-only local pre-embark planner, mathematical optimizer, and What-if simulator for *Darkest Dungeon 1*.

Built with a **Rust backend + Python CPU scientific computing engine (OR-Tools CP-SAT / NumPy) + React/TypeScript local web dashboard + low-token CLI**, `dd1-advisor` parses your real local game files and save snapshots in memory to produce transparent, interactive, auto-checking Hamlet preparation plans.

## Key Features

- **100% Read-Only & Zero Memory Reading**: Strictly reads local Steam game assets and binary DSON save files into memory copies—never modifies game or save directories and never inspects game process memory. Automatically detects Windows Steam installations and save slots.
- **Dual-Core CPU Scientific Engine**:
  - **165-Brain Combat Simulation**: Runs 80-trial Common Random Numbers (CRN) full-expedition simulations powered by the game's real monster AI tables, reporting four physical metrics—**Turn-1 Suppression / Affliction Risk / Death's Door Risk / Expected Net Profit**—alongside Boss mechanism checks and three torch strategies (Radiant / Dim / Torchless).
  - **Multi-Week Unified Hamlet Economy (CP-SAT)**: Jointly optimizes building upgrades, Blacksmith & Guild upgrades, Sanitarium & stress-relief care, Nomad Wagon trinkets, heirloom exchanges, Stage Coach recruitment, and provisions (**Full / Budget** tiers).
- **Eyes-vs-Brain Separation**: Automatically locks a weekly plan when returning to the Hamlet or entering a new week; live save polling checks off completed checklist items without jumping or rewriting your plan mid-prep, with manual refresh available on demand.
- **Interactive What-If Sandbox**:
  - Switch between **Conservative / Standard / Aggressive** risk profiles or click **#1 / #2 / #3** route cards to preview live town-checklist and budget updates in milliseconds.
  - One-click **"Town Prep Done · Embark As-Is"** mode skips extra town spending and computes embark risks and provisions strictly from your current live roster and wallet.
  - Pin or exclude heroes, mark heroes as do-not-dismiss, adjust torch light or gold reserve floor, defer individual checklist items, or test-buy Nomad trinkets; locking a route keeps backup routes visible so you can switch back anytime.
- **Eye-Friendly Dual-Theme Dashboard**: Defaults to a low-glare warm ceramic-sandstone light theme with a one-click soft dark theme toggle, surfacing actionable checklists and key numbers while keeping detailed rationales collapsed on demand.
- **Low-Token CLI**: `dd1-cli brief` condenses your entire estate status and Top-3 routes into under 600 characters, paired with `inspect` drill-downs and zero-side-effect `whatif` simulations.

## Project Layout

```text
dd1-advisor/
├── backend/            # Rust workspace (dd1-model / dd1-dson / dd1-gamedata / dd1-server / dd1-cli)
├── calc/               # Python 3.12+ CPU scientific engine (uv + OR-Tools CP-SAT + NumPy + Pydantic)
├── web/                # React 19 + TypeScript + Vite local web dashboard
└── start-advisor.ps1   # Windows one-click launcher (auto-checks builds and opens the dashboard)
```

## Prerequisites

- Windows (auto-detects Steam *Darkest Dungeon 1* installations; custom paths supported via CLI flags, env vars, or `data/config.json`)
- [Rust toolchain](https://rustup.rs/) (`cargo`)
- [uv](https://docs.astral.sh/uv/) + Python 3.12+
- Node.js 22+ and [pnpm](https://pnpm.io/)

## Quick Start (Windows PowerShell)

### 1. Install Dependencies

```powershell
# Python scientific computing engine
Set-Location calc; uv sync

# Web dashboard dependencies
Set-Location ..\web; pnpm install
```

### 2. Launch Local Dashboard

From the repository root:

```powershell
.\start-advisor.ps1
```

The launcher checks and builds the Release Rust binaries and web bundle as needed, starts the local server, and opens the dashboard in your browser (default `http://127.0.0.1:18420`).

### 3. CLI Usage (Optional)

```powershell
# Compact estate & Top-3 route briefing (<= 600 chars)
.\backend\target\release\dd1-cli.exe brief

# Targeted drill-downs (route / hero / roster / hamlet / trinkets / curio)
.\backend\target\release\dd1-cli.exe inspect route 1
.\backend\target\release\dd1-cli.exe inspect roster
.\backend\target\release\dd1-cli.exe inspect hamlet

# Zero-write What-if simulation (e.g., embark immediately without extra town spending)
.\backend\target\release\dd1-cli.exe whatif --embark-as-is
```

## Running Tests

```powershell
# Rust tests & strict Clippy checks
Set-Location backend; cargo test --workspace; cargo clippy --workspace --all-targets -- -D warnings

# Python scientific computing regression suite
Set-Location calc; uv run pytest -v

# Frontend typecheck, unit tests & production build
Set-Location web; npx tsc --noEmit; pnpm run test; pnpm run build
```

## Disclaimer

This is an unofficial open-source local companion tool and is not affiliated with Red Hook Studios. No *Darkest Dungeon 1* game assets are distributed in this repository; all static data is parsed locally and read-only at runtime from your own legitimate game installation.

## License

This project is licensed under the [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE).
