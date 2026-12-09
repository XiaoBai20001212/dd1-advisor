# dd1-advisor

简体中文 | [English](README.en.md)

《暗黑地牢 1》（*Darkest Dungeon 1*）本地只读出征规划与科学计算助手。

采用 **Rust 主后端 + Python CPU 科学计算引擎（OR-Tools CP-SAT / NumPy）+ React/TS 本地网页看板 + 低 Token CLI** 架构，直接读取你本机游戏静态数据与存档副本，在城镇出征前给出透明、可试算、自动核销打勾的决策方案。

## 核心特点

- **100% 只读游戏与存档，绝不读取进程内存**：仅只读解析本地 Steam 游戏目录静态数据与 DSON 二进制存档进入内存副本，不修改任何游戏或存档文件，支持自动探测 Windows Steam 路径。
- **双核科学计算（纯 CPU）**：
  - **165 套原厂怪物 AI 战斗仿真**：基于真实游戏数据执行 80 局 CRN 整局演习，直接呈现四项物理指标——**首轮压制 / 折磨风险 / 死门风险 / 预计净赚**，并支持 Boss 机制校验与三档火把（满亮 / 暗火 / 无光）。
  - **多周统一经济 CP-SAT 求解**：联合优化建筑升级、铁匠铺与公会锻造/技能、疗养院与减压休整、游牧民货车、传家宝兑换、马车招新及出征补给（带足 / 省钱）。
- **眼睛与大脑分离**：回城或进入新一周自动锁定当周计划；镇上操作期间不中途跳刷，仅实时同步存档自动打勾；支持手动按现状刷新。
- **实时 What-if 反事实试算**：
  - 切换 **保守 / 标准 / 激进** 风格或点选 **#1 / #2 / #3** 路线实时联动左栏城镇清单与预算；
  - 一键 **「镇上已打点完 · 按现状出发」** 跳过额外城镇花销，直接按当前实时状态核算风险与补给；
  - 支持锁定/排除英雄、保留不踢、调整火把/备用金、暂缓某项待办或试买饰品，确认后锁定并继续保留备选路线随时切回。
- **护眼双主题宽屏看板**：默认柔和暖陶砂浅色主题，右上角一键切换柔和暗夜，核心操作与数字置顶、详细理由默认折叠。
- **极低 Token CLI**：`dd1-cli brief` 将完整庄园态势与 Top-3 路线压缩至 600 字符内，另提供 `inspect` 单点钻取与 `whatif` 本地无副作用试算。

## 目录结构

```text
dd1-advisor/
├── backend/            # Rust Workspace（dd1-model / dd1-dson / dd1-gamedata / dd1-server / dd1-cli）
├── calc/               # Python 3.12+ CPU 科学计算引擎（uv + OR-Tools CP-SAT + NumPy + Pydantic）
├── web/                # React 19 + TypeScript + Vite 本地网页看板
└── start-advisor.ps1   # Windows 一键启动脚本（自动编译检查并打开本地看板）
```

## 环境要求

- Windows（支持 Steam 版《暗黑地牢 1》路径自动探测，也可通过环境变量或 CLI 参数指定目录）
- [Rust 工具链](https://rustup.rs/)（`cargo`）
- [uv](https://docs.astral.sh/uv/) + Python 3.12+
- Node.js 22+ 与 [pnpm](https://pnpm.io/)

## 快速开始（Windows PowerShell）

### 1. 安装依赖

```powershell
# Python 科学计算依赖
Set-Location calc; uv sync

# 前端依赖
Set-Location ..\web; pnpm install
```

### 2. 一键启动本地看板

回到仓库根目录执行：

```powershell
.\start-advisor.ps1
```

脚本会自动检查并编译 Release 后端与前端静态产物，启动本地服务并打开浏览器（默认 `http://127.0.0.1:18420`）。

### 3. 命令行工具（可选）

```powershell
# 查看 600 字以内本周极简简报
.\backend\target\release\dd1-cli.exe brief

# 单点钻取（路线 / 英雄 / 名册 / 庄园 / 饰品 / 奇物）
.\backend\target\release\dd1-cli.exe inspect route 1
.\backend\target\release\dd1-cli.exe inspect roster
.\backend\target\release\dd1-cli.exe inspect hamlet

# 无副作用反事实试算（例如：跳过城镇花销按现状直接出发）
.\backend\target\release\dd1-cli.exe whatif --embark-as-is
```

## 运行测试

```powershell
# Rust 单元测试与静态检查
Set-Location backend; cargo test --workspace; cargo clippy --workspace --all-targets -- -D warnings

# Python 科学计算回归测试
Set-Location calc; uv run pytest -v

# 前端类型检查、单测与构建
Set-Location web; npx tsc --noEmit; pnpm run test; pnpm run build
```

## 声明

本项目为非官方开源本地辅助工具，与 Red Hook Studios 无关联，不包含任何《暗黑地牢 1》游戏资源文件，所有静态数据均在运行时从用户本机合法安装的游戏目录只读解析生成。

## 开源协议

本项目基于 [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE) 协议开源。
