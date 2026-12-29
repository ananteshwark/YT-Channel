"""Pipeline command line.

    python -m pipeline setup        validate config.yaml + .env, create the database, check tools
    python -m pipeline run-daily    run trend research now and send today's ideas card
    python -m pipeline serve        worker + scheduler (what the Docker service runs)
    python -m pipeline bot          Telegram approval bot
    python -m pipeline status       recent videos, queue, Claude spend, YouTube quota
    python -m pipeline settings-ui  local settings page for every setting and key (http://127.0.0.1:8787)
    python -m pipeline settings-link print the settings page's access link
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

from pipeline import choices, db, keys, logs, settings

REQUIRED_PHASE1 = [k.name for k in keys.required(1)]
OPTIONAL_PHASE1 = [k.name for k in keys.KEYS if k.phase == 1 and not k.required]


def cmd_setup() -> int:
    ok = True
    try:
        cfg = settings.load()
        print(f"✔ config.yaml valid: {cfg['brand']['name']} {cfg['brand']['youtube_handle']}, niche={cfg['niche']['id']}")
    except settings.ConfigError as exc:
        print(f"✘ {exc}")
        return 1
    for d in cfg.get("open_decisions", []):
        print(f"! open decision ({d['id']}, blocks phase {d['blocks_phase']}): {d['summary']}")
    for c in choices.conflicts(cfg["choices"]):
        print(f"! choice conflict: {c}")
    from pipeline import catalog

    est = catalog.estimate(cfg)
    extra = " + voice actors" if est["has_unknown"] else ""
    print(f"· estimated tool cost: ${est['total']:.2f}/month{extra} at {est['videos_per_month']} videos "
          f"(budget ${cfg['llm']['monthly_budget_usd']:g}; free options: docs/FREE_OPTIONS.md)")
    required = set(REQUIRED_PHASE1)
    if "claude" in cfg["llm"]["routing"].values() or "claude_web_search" in cfg["research"]["discovery"]:
        required.add("ANTHROPIC_API_KEY")
    for name in sorted(required):
        present = bool(os.environ.get(name))
        ok &= present
        print(f"{'✔' if present else '✘'} {name} {'set' if present else 'MISSING (see .env.example)'}")
    for name in OPTIONAL_PHASE1:
        if name in required:
            continue
        present = bool(os.environ.get(name))
        print(f"{'✔' if present else '·'} {name} {'set' if present else 'not set (optional)'}")
    if "local" in cfg["llm"]["routing"].values():
        from pipeline.settings_ui.checks import ollama_check

        local = ollama_check()
        ok &= local.ok
        print(f"{'✔' if local.ok else '✘'} {local.message}")
    for tool in ("ffmpeg", "ffprobe"):
        found = shutil.which(tool)
        ok &= bool(found)
        print(f"{'✔' if found else '✘'} {tool} {'found' if found else 'not installed'}")
    try:
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10)
        print(f"✔ GPU: {gpu.stdout.strip()}" if gpu.returncode == 0 else "· no NVIDIA GPU visible (Whisper will be slow)")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        print("· nvidia-smi not found (Whisper will be slow on CPU)")
    music = settings.path(cfg["music"]["library_dir"], "manifest.yaml")
    print(f"{'✔' if music.exists() else '·'} music manifest {'found' if music.exists() else 'missing: videos render without music'}")
    db.init()
    print(f"✔ database ready ({db.database_url().split('://')[0]})")
    return 0 if ok else 1


def cmd_status() -> None:
    from sqlalchemy import func

    from pipeline import llm, youtube_api
    from pipeline.db import Job, Video, select

    db.init()
    with db.session() as s:
        for v in s.scalars(select(Video).order_by(Video.created_at.desc()).limit(10)):
            print(f"{v.id:45s} {v.status}")
        counts = dict(s.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    print(f"queue: {counts}")
    print(f"Claude spend this month: ${llm.month_to_date_usd():.2f} of ${settings.load()['llm']['claude_hard_stop_usd']} cap")
    print(f"YouTube read quota today: {youtube_api.units_used()} units")


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["setup", "run-daily", "serve", "bot", "status", "settings-ui",
                                           "settings-link"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--host", default="127.0.0.1", help="settings-ui bind address")
    ap.add_argument("--port", type=int, default=8787, help="settings-ui port")
    ap.add_argument("--allow-host", action="append", default=[],
                    help="extra Host header the settings page accepts (e.g. mybox.local:8787)")
    args = ap.parse_args()
    logs.setup()
    if args.command == "setup":
        return cmd_setup()
    if args.command == "settings-link":
        from pipeline.settings_ui import server

        print(server.access_link(args.port))
        return 0
    if args.command == "settings-ui":
        from pipeline.settings_ui import server

        server.serve(args.host, args.port, args.allow_host)
        return 0
    settings.load()
    if args.command == "run-daily":
        from pipeline import jobqueue, llm, orchestrator
        from pipeline.stages.trends.__main__ import run

        llm.set_dry_run(args.dry_run)
        db.init()
        orchestrator.register_handlers()
        run(dry_run=args.dry_run)
        if not args.dry_run:
            while jobqueue.run_one():
                pass
    elif args.command == "serve":
        from pipeline import orchestrator

        orchestrator.run()
    elif args.command == "bot":
        from pipeline.stages.approval import bot

        db.init()
        bot.run()
    elif args.command == "status":
        cmd_status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
