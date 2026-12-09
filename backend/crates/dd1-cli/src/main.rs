mod whatif;

use anyhow::{bail, Result};
use clap::{Parser, Subcommand, ValueEnum};
use dd1_model::{RiskMode, TorchStrategy};
use dd1_server::{
    render_brief, render_inspect, render_plan_summary, AdvisorRuntime, RuntimeOverrides,
};
use std::path::PathBuf;

#[derive(Debug, Parser)]
#[command(name = "dd1-cli", about = "《暗黑地牢 1》低 Token 本地军师命令行工具")]
struct Cli {
    /// Explicit Darkest Dungeon 1 installation directory (read-only).
    #[arg(long, global = true)]
    game_dir: Option<PathBuf>,

    /// Explicit save root or profile_N directory (read-only).
    #[arg(long, global = true)]
    save_dir: Option<PathBuf>,

    /// Explicit save profile slot name (e.g. `profile_0`). Fails cleanly if missing.
    #[arg(long, global = true)]
    profile_slot: Option<String>,

    /// Runtime data directory (default: <project_root>/data).
    #[arg(long, global = true)]
    data_dir: Option<PathBuf>,

    /// Python dd1_calc directory (default: <project_root>/calc).
    #[arg(long, global = true)]
    calc_dir: Option<PathBuf>,

    #[command(subcommand)]
    command: Commands,
}

#[derive(Debug, Subcommand)]
enum Commands {
    /// 扫描本机游戏目录并重建静态真值库 data/gamedata.json
    Scan,
    /// 输出极低 Token 中文简报（目标 300-600 字，100% 同源）
    Brief,
    /// 读取或触发本周锁定决策计划（同周默认命中缓存零抖动）
    Plan {
        /// 强制重新调用 Python 计算引擎并覆盖本周锁定计划
        #[arg(long)]
        replan: bool,

        /// 风险偏好（切换时自动重算并锁定）
        #[arg(long, value_enum)]
        risk: Option<RiskArg>,

        /// 以原始 JSON 格式输出完整计划
        #[arg(long)]
        json: bool,
    },
    /// 单点钻取：hero <guid> | quest <index> | route <rank> | roster | quests | trinkets | hamlet | curio <dungeon> | unknown
    Inspect {
        /// 钻取对象类型：hero | quest | route | plan | roster | quests | trinkets | hamlet | curio | unknown
        kind: String,

        /// 对象标识（roster/quests/trinkets/hamlet/unknown/curio 时可省略）
        id: Option<String>,

        /// 以 JSON 格式输出钻取结果
        #[arg(long)]
        json: bool,
    },
    /// 本地只读反事实试算（默认 0 写盘输出 <=450 字紧凑 Delta；加 --commit 护锁覆写本周计划）
    Whatif(whatif::WhatIfArgs),
}

#[derive(Debug, Clone, Copy, ValueEnum)]
pub(crate) enum RiskArg {
    Steady,
    Balanced,
    Bold,
}

impl From<RiskArg> for RiskMode {
    fn from(value: RiskArg) -> Self {
        match value {
            RiskArg::Steady => Self::Steady,
            RiskArg::Balanced => Self::Balanced,
            RiskArg::Bold => Self::Bold,
        }
    }
}

#[derive(Debug, Clone, Copy, ValueEnum)]
pub(crate) enum TorchArg {
    Radiant,
    Dim,
    Torchless,
}

impl From<TorchArg> for TorchStrategy {
    fn from(value: TorchArg) -> Self {
        match value {
            TorchArg::Radiant => Self::Radiant,
            TorchArg::Dim => Self::Dim,
            TorchArg::Torchless => Self::Torchless,
        }
    }
}

fn main() {
    if let Err(err) = run() {
        eprintln!("错误：{err:#}");
        std::process::exit(1);
    }
}

fn run() -> Result<()> {
    let cli = Cli::parse();
    let overrides = RuntimeOverrides {
        game_dir: cli.game_dir,
        save_dir: cli.save_dir,
        data_dir: cli.data_dir,
        calc_dir: cli.calc_dir,
        profile_slot: cli.profile_slot,
        ..Default::default()
    };
    let runtime = AdvisorRuntime::from_overrides_oneshot(&overrides)?;

    match cli.command {
        Commands::Scan => cmd_scan(&runtime),
        Commands::Brief => cmd_brief(&runtime),
        Commands::Plan { replan, risk, json } => {
            cmd_plan(&runtime, replan, risk.map(Into::into), json)
        }
        Commands::Inspect { kind, id, json } => cmd_inspect(&runtime, &kind, id.as_deref(), json),
        Commands::Whatif(args) => whatif::cmd_whatif(&runtime, &args),
    }
}

fn cmd_scan(runtime: &AdvisorRuntime) -> Result<()> {
    let result = runtime.scan_gamedata(true)?;
    let gd = &result.gamedata;
    let dlcs: Vec<&str> = gd.installed_dlcs.iter().map(|d| d.id.as_str()).collect();
    println!(
        "静态真值库已生成：{}（计算精简库：{}）",
        runtime.config().gamedata_path().display(),
        runtime.config().gamedata_calc_path().display()
    );
    println!(
        "指纹：{} | 已装 DLC：{}",
        gd.game_fingerprint,
        if dlcs.is_empty() {
            "无".to_owned()
        } else {
            dlcs.join("、")
        }
    );
    println!(
        "统计：英雄 {} | 怪物变体 {} | 饰品 {} | 怪癖 {} | 奇物 {} | 扎营技 {} | 中文词条 {}",
        gd.heroes.len(),
        gd.monsters.len(),
        gd.trinkets.len(),
        gd.quirks.len(),
        gd.curios.len(),
        gd.camping_skills.len(),
        gd.localization_zh.len()
    );
    Ok(())
}

fn cmd_brief(runtime: &AdvisorRuntime) -> Result<()> {
    let bundle = runtime.load_bundle(false, None, false)?;
    print!("{}", render_brief(&bundle));
    Ok(())
}

fn cmd_plan(
    runtime: &AdvisorRuntime,
    replan: bool,
    risk: Option<RiskMode>,
    as_json: bool,
) -> Result<()> {
    let bundle = runtime.load_bundle(replan, risk, false)?;
    if as_json {
        let out = serde_json::json!({
            "recalculated": bundle.last_sync_recalculated,
            "sync_reason": bundle.last_sync_reason,
            "plan_state": bundle.plan_state,
        });
        println!("{}", serde_json::to_string_pretty(&out)?);
    } else {
        print!("{}", render_plan_summary(&bundle));
    }
    Ok(())
}

fn cmd_inspect(
    runtime: &AdvisorRuntime,
    kind: &str,
    id: Option<&str>,
    as_json: bool,
) -> Result<()> {
    let bundle = runtime.load_bundle(false, None, false)?;
    match render_inspect(&bundle, kind, id) {
        Ok(res) => {
            if as_json {
                println!("{}", serde_json::to_string_pretty(&res)?);
            } else {
                print!("{}", res.markdown);
            }
            Ok(())
        }
        Err(err) => bail!("{err}"),
    }
}
