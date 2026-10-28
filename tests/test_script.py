import copy
import json

from pipeline import db, llm
from pipeline.db import Idea, Job, Script, Source, Video, select
from pipeline.stages.script import __main__ as stage
from pipeline.stages.script import variation, writer
from tests.conftest import drain


def test_quote_matching_is_strict_but_tolerates_formatting():
    src = "Retail prices peaked at 6.23 dollars per dozen, about 8 weeks later."
    assert writer.quote_in_source("retail prices  peaked at 6.23 dollars", src)
    assert writer.quote_in_source("“Retail prices peaked at 6.23 dollars per dozen”", src)
    assert not writer.quote_in_source("Retail prices peaked at 9.99 dollars per dozen", src)
    assert not writer.quote_in_source("short", src)


def test_number_in_text():
    assert writer.number_in_text(4.25, "hit 4.25 dollars")
    assert writer.number_in_text(1200, "about 1,200 banks")
    assert writer.number_in_text(43, "43 million hens")
    assert not writer.number_in_text(4.2, "hit 4.25 dollars")
    assert not writer.number_in_text(3, "13 banks")


def _sources():
    rows = []
    with db.session() as s:
        s.add(Video(id="v", topic="t"))
    for n, f in enumerate(llm.fixture("sources"), 1):
        rows.append(Source(video_id="v", ref=f"S{n}", url=f["url"], domain=f["domain"], title=f["title"],
                           text_path="", sha256=""))
        rows[-1]._text = f["text"]
    return rows


def test_fabricated_quote_and_unknown_source_are_caught(monkeypatch):
    srcs = _sources()
    monkeypatch.setattr(writer, "load_text", lambda s: s._text)
    script = copy.deepcopy(llm.fixture("script"))
    assert writer.verify_claims(script, srcs)[2] == []
    script["scenes"][2]["claims"][0]["quote"] = "avian influenza wiped out 90 million hens overnight"
    script["scenes"][3]["claims"][0]["source_refs"] = ["S9"]
    problems = writer.verify_claims(script, srcs)[2]
    assert any("quote not found" in p for p in problems)
    assert any("unknown source" in p for p in problems)


def test_structural_checks():
    script = copy.deepcopy(llm.fixture("script"))
    issues = writer.structural_issues(script)
    assert any("words" in i for i in issues)               # fixture is deliberately short
    assert not any("hook" in i or "end_screen" in i for i in issues)
    script["scenes"] = script["scenes"][1:-1]
    issues = writer.structural_issues(script)
    assert any("open with a hook" in i for i in issues) and any("end_screen" in i for i in issues)


def test_variation_avoids_recent_structures_and_styles():
    with db.session() as s:
        for i, st in enumerate(["cold_open_mystery", "myth_vs_reality", "timeline"]):
            s.add(Video(id=f"old{i}", topic="t", structure=st, intro_style="question", pacing="brisk",
                        visual_style="ledger_paper", created_at=db.utcnow()))
    pick = variation.pick()
    assert pick["structure"] not in {"cold_open_mystery", "myth_vs_reality", "timeline"}
    assert pick["intro_style"] != "question" and pick["pacing"] != "brisk"
    assert pick["visual_style"] != "ledger_paper"
    assert variation.next_style("ledger_paper") != "ledger_paper"


def test_research_to_script_card_end_to_end(capsys):
    from pipeline.stages.approval import cards  # noqa: F401 - registers send_script

    with db.session() as s:
        s.add(Idea(id=1, run_date="d", topic="Why egg prices spiked", angle="a"))
        s.add(Video(id="eggs", idea_id=1, topic="Why egg prices spiked", angle="a"))
    stage.research({"video_id": "eggs"})
    assert drain() == ["script", "send_script"]
    with db.session() as s:
        sc = s.scalars(select(Script).where(Script.video_id == "eggs")).one()
        assert sc.status == "pending" and sc.factcheck["claims_supported"] == 5
        assert len(s.scalars(select(Source).where(Source.video_id == "eggs")).all()) == 5
        v = s.get(Video, "eggs")
        assert v.status == "script_review" and len(v.title_options) == 5 and v.structure
    sidecar = json.loads(open(sc.json_path.replace("script.", "claims."), encoding="utf-8").read())
    assert all(c["source_urls"] for c in sidecar)
    assert "✅ Approve" in capsys.readouterr().out


def test_not_enough_sources_fails_video_and_alerts(monkeypatch, capsys):
    monkeypatch.setattr(llm, "fixture", lambda name: [] if name == "sources" else {})
    with db.session() as s:
        s.add(Video(id="thin", topic="t"))
    stage.research({"video_id": "thin"})
    with db.session() as s:
        assert s.get(Video, "thin").status == "failed"
        assert not s.scalars(select(Job).where(Job.kind == "script")).all()
    assert "need 5" in capsys.readouterr().out
