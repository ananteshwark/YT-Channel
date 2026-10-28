"""The setup questions (Q1-Q11), what each answer changes in config.yaml, and known conflicts."""
from __future__ import annotations

QUESTIONS: dict[str, dict] = {
    "q1_niche": {"label": "Q1 Niche", "default": "A", "options": {
        "A": "Money & economics explainers", "B": "Tech & AI explainers",
        "C": "History mysteries & forgotten stories", "D": "Science & space explainers"}},
    "q2_languages": {"label": "Q2 Languages + channel structure", "default": "A", "options": {
        "A": "One channel; every video and Short carries hi/es/de/fr audio tracks",
        "B": "One channel, staggered: English + Hindi first, es/de/fr after 30 videos",
        "C": "Hybrid: main channel with es/de/fr + a separate Hindi channel",
        "D": "5 separate channels, one per language (slowest to monetise)"}},
    "q3_brand": {"label": "Q3 Brand + handles", "default": "A", "options": {
        "A": "The Why Ledger, @TheWhyLedger", "B": "Buried Chapters, @BuriedChapters",
        "C": "Language-suffixed handles (only with Q2 = C or D)", "D": "Suggest 10 more",
        "custom": "Custom (set name and handles under Channel)"}},
    "q4_voice": {"label": "Q4 Voice", "default": "A", "options": {
        "A": "I record English + Hindi; my disclosed cloned voice for es/de/fr",
        "B": "My disclosed cloned voice for all five languages",
        "C": "Native-speaker voice actors for non-English",
        "D": "Licensed stock TTS (highest demonetisation risk)"}},
    "q5_cadence": {"label": "Q5 Upload cadence", "default": "A", "options": {
        "A": "3 long-form a week + 1 Short and 1 Reel a day",
        "B": "2 long-form a week + 2 Shorts and 2 Reels a day",
        "C": "5 long-form a week + 2 Shorts and 2 Reels a day"}},
    "q6_length": {"label": "Q6 Long-form length", "default": "A", "options": {
        "A": "8–12 minutes", "B": "15–20 minutes, series-style"}},
    "q7_budget": {"label": "Q7 Monthly tool budget", "default": "B", "options": {
        "A": "Under USD 25: local models, free stock APIs",
        "B": "USD 25–75: Claude API + voice tool starter plan",
        "C": "USD 75–200: premium voice, AI B-roll, hosted scheduler"}},
    "q8_approvals": {"label": "Q8 Where you approve", "default": "A", "options": {
        "A": "Telegram bot", "B": "WhatsApp via Twilio", "C": "Email digest"}},
    "q9_translation_review": {"label": "Q9 Translation review", "default": "A", "options": {
        "A": "I review Hindi; back-translation + paid native reviewer for es/de/fr (first 10 videos)",
        "B": "Automated checks only", "C": "Native reviewer for every video in every language"}},
    "q10_dubs": {"label": "Q10 How dubbed tracks are made", "default": "A", "options": {
        "A": "Own cloned voice, uploaded as audio tracks", "B": "YouTube auto-dubbing (once eligible)",
        "C": "Own-voice dubs on long-form, auto-dubbing on Shorts"}},
    "q11_instagram": {"label": "Q11 Instagram posting", "default": "A", "options": {
        "A": "Reel sent to my phone; I post with Meta AI translation on", "B": "Posted by API, English only"}},
}

# Settings an answer implies. Applied when you change the answer on the settings page.
EFFECTS: dict[str, dict[str, dict[tuple, object]]] = {
    "q5_cadence": {
        "A": {("cadence", "long_form_per_week"): 3, ("cadence", "long_form_days"): ["mon", "wed", "fri"],
              ("cadence", "shorts_per_day"): 1, ("cadence", "reels_per_day"): 1},
        "B": {("cadence", "long_form_per_week"): 2, ("cadence", "long_form_days"): ["tue", "fri"],
              ("cadence", "shorts_per_day"): 2, ("cadence", "reels_per_day"): 2},
        "C": {("cadence", "long_form_per_week"): 5, ("cadence", "long_form_days"): ["mon", "tue", "wed", "thu", "fri"],
              ("cadence", "shorts_per_day"): 2, ("cadence", "reels_per_day"): 2},
    },
    "q6_length": {
        "A": {("long_form", "min_minutes"): 8, ("long_form", "max_minutes"): 12},
        "B": {("long_form", "min_minutes"): 15, ("long_form", "max_minutes"): 20},
    },
    "q7_budget": {
        "A": {("llm", "monthly_budget_usd"): 25, ("llm", "claude_hard_stop_usd"): 20},
        "B": {("llm", "monthly_budget_usd"): 75, ("llm", "claude_hard_stop_usd"): 45},
        "C": {("llm", "monthly_budget_usd"): 200, ("llm", "claude_hard_stop_usd"): 100},
    },
}


def conflicts(c: dict) -> list[str]:
    """Combinations of answers that can't all be honoured. Shown on the settings page and by `make setup`."""
    out = []
    if c.get("q4_voice") == "C" and c.get("q7_budget") in {"A", "B"}:
        out.append("Q4 = C (voice actors) costs far more than the Q7 budget: about 4 tracks per video.")
    if c.get("q4_voice") in {"C", "D"} and c.get("q10_dubs") == "A":
        out.append("Q10 = A means your own cloned voice, but Q4 says the non-English voices are "
                   + ("voice actors." if c.get("q4_voice") == "C" else "stock TTS."))
    if c.get("q3_brand") == "C" and c.get("q2_languages") not in {"C", "D"}:
        out.append("Q3 = C (language-suffixed handles) only applies when Q2 is C or D.")
    if c.get("q5_cadence") in {"B", "C"} and c.get("q6_length") == "A":
        out.append("Q5 = B/C needs 14 Shorts a week from few long videos; cuts will repeat or be weak.")
    if c.get("q6_length") == "B":
        out.append("Q6 = B: videos over 15 minutes need a phone-verified channel.")
    if c.get("q8_approvals") != "A":
        out.append("Only the Telegram approval channel (Q8 = A) is built so far.")
    if c.get("q1_niche") != "A":
        out.append("Niche keywords, credible domains and trend feeds in config.yaml are tuned for Q1 = A; "
                   "update them under Niche and Research.")
    return out
