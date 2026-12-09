"""CLI stdin/stdout & --daemon entrypoint for `python -m dd1_calc`."""

from __future__ import annotations

import argparse
import logging
import sys

from dd1_calc.daemon import run_daemon
from dd1_calc.econ_models import WhatIfConflictError
from dd1_calc.engine import run_calculation
from dd1_calc.models import CalcRequest


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 on Windows stdin/stdout/stderr to avoid GBK/cp936 corruption."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="dd1_calc", add_help=True)
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="以 JSON-Lines 常驻 Worker 模式运行，隔离 fd 1 协议流并缓存静态真值库",
    )
    parser.add_argument(
        "--gamedata",
        default="",
        help="常驻模式启动时预加载的 gamedata_calc.json / gamedata.json 路径",
    )
    return parser.parse_args(argv)


def _run_oneshot() -> int:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="[dd1_calc] %(levelname)s %(message)s",
    )
    logger = logging.getLogger("dd1_calc")
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            logger.error("stdin 为空，未收到 CalcRequest JSON")
            return 2
        request = CalcRequest.model_validate_json(raw_input)
        logger.info(
            "开始计算第 %d 周方案（risk_mode=%s, seed=%d）",
            request.snapshot.week,
            request.risk_mode,
            request.seed,
        )
        response = run_calculation(request)
        sys.stdout.write(response.model_dump_json(indent=None))
        sys.stdout.write("\n")
        sys.stdout.flush()
        return 0
    except (WhatIfConflictError, ValueError) as exc:
        msg = " ".join(str(exc).splitlines()).strip() or "试算约束存在冲突，无法执行"
        sys.stderr.write(f"WhatIfConflictError: {msg}\n")
        sys.stderr.flush()
        return 1
    except Exception as exc:  # noqa: BLE001
        logger.exception("计算引擎执行失败：%s", exc)
        return 1


def main(argv: list[str] | None = None) -> int:
    """Dispatch `--daemon` long-lived mode or legacy one-shot stdin/stdout mode."""
    _ensure_utf8_stdio()
    args = _parse_args(argv)
    if args.daemon:
        return run_daemon(args.gamedata)
    return _run_oneshot()


if __name__ == "__main__":
    raise SystemExit(main())
