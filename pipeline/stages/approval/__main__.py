"""Run the Telegram approval bot, or print a sample card with --dry-run."""
from __future__ import annotations

import argparse

from pipeline import db, llm, logs, settings


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print a sample ideas card; send nothing")
    args = ap.parse_args()
    logs.setup()
    settings.load()
    db.init()
    if args.dry_run:
        llm.set_dry_run(True)
        from pipeline.db import Idea
        from pipeline.stages.approval import cards

        with db.session() as s:
            ideas = [Idea(run_date="dry", topic=f"Sample idea {n}", angle="A one-line angle", score=1 - n / 10)
                     for n in range(1, 4)]
            s.add_all(ideas)
            s.flush()
            ids = [i.id for i in ideas]
        cards.send_ideas({"idea_ids": ids})
        return
    from pipeline.stages.approval import bot

    bot.run()


if __name__ == "__main__":
    main()
