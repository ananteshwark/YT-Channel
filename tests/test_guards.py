from pipeline import db
from pipeline.db import Script, Video
from pipeline.guards import policy, similarity

BASE = ("Inflation is the rate at which prices rise. Central banks raise interest rates to slow it, "
        "which makes borrowing more expensive and cools spending across the economy. ") * 20


def _store(video_id, text, lang="en", status="approved"):
    r = similarity.check(text, lang, video_id)
    with db.session() as s:
        s.add(Video(id=video_id, topic=video_id))
        s.add(Script(video_id=video_id, lang=lang, text=text, json_path="x", embedding=r.vector, status=status))


def test_near_duplicate_script_is_rejected():
    _store("v1", BASE)
    r = similarity.check(BASE + " One extra sentence.", "en", "v2")
    assert not r.ok and r.max_similarity > 0.85 and r.closest_video_id == "v1"


def test_different_script_passes():
    _store("v1", BASE)
    other = ("Airlines earn thin margins because fuel, aircraft leases and labour are huge fixed costs, "
             "and competition on popular routes pushes ticket prices down. ") * 20
    assert similarity.check(other, "en", "v2").ok


def test_other_languages_and_same_video_are_exempt():
    _store("v1", BASE, lang="en")
    assert similarity.check(BASE, "hi", "v1").ok       # translation of the approved script
    assert similarity.check(BASE, "en", "v1").ok       # a revision of the same video


def test_rejected_scripts_do_not_count():
    _store("v1", BASE, status="rejected")
    assert similarity.check(BASE, "en", "v2").ok


def test_financial_advice_is_blocked():
    assert not policy.check_script_text("So you should buy this stock before Friday.").ok
    assert not policy.check_script_text("It offers guaranteed returns of 12%.").ok
    assert policy.check_script_text("Some investors bought bonds; here's why that made sense to them.").ok


def test_clickbait_titles_and_long_thumbnails_flagged():
    assert not policy.check_title("You WON'T BELIEVE What Banks Do!!").ok
    assert policy.check_title("How Banks Actually Create Money").ok
    assert not policy.check_thumbnail_text("This is way too many words").ok
    assert policy.check_thumbnail_text("$6 EGGS?").ok


def test_unlicensable_visual_queries_blocked():
    assert not policy.check_visual_query("news footage of the fed chair").ok
    assert not policy.check_visual_query("deepfake of a famous ceo").ok
    assert policy.check_visual_query("stock market trading floor screens").ok


def test_niche_gate():
    assert policy.niche_fit("Why the rupee is falling against the dollar")[0]
    assert not policy.niche_fit("Celebrity gossip roundup")[0]
    assert not policy.niche_fit("Best goals of the football season")[0]
