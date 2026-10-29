"""HTML for the settings page. Server-rendered; a little JS for tabs and the test buttons."""
from __future__ import annotations

from html import escape

from pipeline import catalog, choices, keys
from pipeline.settings_ui import checks, store

CSS = """
:root{--bg:#f6f5f1;--panel:#fff;--ink:#1d1d1b;--muted:#5f5e58;--line:#e2dfd6;--accent:#b4232c;
--accent-ink:#fff;--ok:#1f7a4d;--ok-bg:#e6f4ec;--warn:#8a5a00;--warn-bg:#fdf3dc;--err:#a3202a;--err-bg:#fbe9ea;
--field:#fff;--focus:#2b6cb0;--radius:10px}
@media (prefers-color-scheme:dark){:root{--bg:#141517;--panel:#1d1f22;--ink:#ecebe7;--muted:#a3a29c;
--line:#33363b;--accent:#e0545c;--accent-ink:#141517;--ok:#5fcf98;--ok-bg:#183326;--warn:#f0c060;--warn-bg:#3a2f14;
--err:#ff8a90;--err-bg:#3d1c1f;--field:#16181a;--focus:#7fb0ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--focus)}
header{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;padding:20px 24px 8px}
header h1{font-size:20px;margin:0}
header .sub{color:var(--muted);font-size:13px}
.layout{display:grid;grid-template-columns:220px 1fr;gap:24px;padding:8px 24px 48px;max-width:1200px}
nav{position:sticky;top:12px;align-self:start;display:flex;flex-direction:column;gap:2px}
nav a{display:block;padding:8px 12px;border-radius:8px;color:var(--ink);text-decoration:none}
nav a[aria-current=page]{background:var(--panel);box-shadow:inset 3px 0 0 var(--accent);font-weight:600}
nav a:hover{background:var(--panel)}
nav .count{float:right;font-size:12px;color:var(--err);font-weight:600}
main{min-width:0}
section.tab{display:none}section.tab.active{display:block}
.no-js section.tab{display:block}
h2{font-size:18px;margin:0 0 4px}
.lead{color:var(--muted);margin:0 0 16px;max-width:70ch}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;margin-bottom:16px}
.card h3{font-size:14px;margin:0 0 12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.field{display:grid;grid-template-columns:minmax(180px,260px) 1fr;gap:6px 16px;padding:10px 0;border-top:1px solid var(--line)}
.field:first-of-type{border-top:0}
.field label.name{font-weight:600}
.help{color:var(--muted);font-size:13px;margin-top:2px}
input[type=text],input[type=password],input[type=number],input[type=time],select,textarea{width:100%;
font:inherit;color:var(--ink);background:var(--field);border:1px solid var(--line);border-radius:8px;padding:7px 10px}
textarea{min-height:110px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px}
textarea.yaml{min-height:60vh}
input:focus,select:focus,textarea:focus,button:focus-visible{outline:2px solid var(--focus);outline-offset:1px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.row input{flex:1 1 220px}
.checks label{display:inline-flex;gap:6px;align-items:center;margin:0 14px 6px 0}
button{font:inherit;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--ink);
padding:7px 12px;cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink);font-weight:600;padding:9px 18px}
.actions{position:sticky;bottom:0;background:linear-gradient(transparent,var(--bg) 30%);padding:16px 0 4px;display:flex;gap:12px;align-items:center}
.badge{display:inline-block;font-size:11px;font-weight:600;padding:1px 7px;border-radius:99px;border:1px solid var(--line);color:var(--muted);margin-left:6px;vertical-align:1px}
.badge.req{color:var(--accent);border-color:var(--accent)}
.state{font-size:13px;color:var(--muted)}.state.set{color:var(--ok)}
.msg{border-radius:8px;padding:10px 14px;margin-bottom:12px}
.msg.ok{background:var(--ok-bg);color:var(--ok)}.msg.warn{background:var(--warn-bg);color:var(--warn)}
.msg.err{background:var(--err-bg);color:var(--err)}
.msg ul{margin:4px 0 0;padding-left:18px}
.result{font-size:13px;margin-top:4px}.result.ok{color:var(--ok)}.result.err{color:var(--err)}
.chats button{margin:4px 6px 0 0}
.row.test{margin:6px 0}
.table{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:left;padding:8px 10px;border-top:1px solid var(--line);vertical-align:top}
thead th{border-top:0;color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
th.over{color:var(--err)}
tr.blocked td{opacity:.6}
details{border-top:1px solid var(--line);padding:8px 0}
details:first-of-type{border-top:0}
summary{cursor:pointer;font-weight:600;padding:4px 0}
form.preset{display:flex;gap:16px;align-items:center;justify-content:space-between;padding:10px 0;border-top:1px solid var(--line)}
form.preset:first-of-type{border-top:0}
dl.status{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}
dl.status dt{color:var(--muted)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;background:var(--bg);padding:1px 5px;border-radius:5px}
@media (max-width:760px){.layout{grid-template-columns:1fr;padding:8px 16px 40px}
nav{position:static;flex-direction:row;overflow-x:auto;gap:4px;padding-bottom:6px}
nav a{white-space:nowrap}nav .count{float:none;margin-left:6px}nav a[aria-current=page]{box-shadow:inset 0 -3px 0 var(--accent)}
.field{grid-template-columns:1fr}header{padding:16px}}
"""

JS = """
document.documentElement.classList.remove('no-js');
const csrf = document.querySelector('meta[name=csrf]').content;
function show(tab){
  document.querySelectorAll('section.tab').forEach(s=>s.classList.toggle('active', s.id==='tab-'+tab));
  document.querySelectorAll('nav a').forEach(a=>a.setAttribute('aria-current', a.dataset.tab===tab?'page':'false'));
}
document.querySelectorAll('nav a').forEach(a=>a.addEventListener('click', e=>{
  e.preventDefault(); show(a.dataset.tab); history.replaceState(null,'','?tab='+a.dataset.tab);}));
show(document.body.dataset.tab);
async function post(url, body){
  const r = await fetch(url,{method:'POST',headers:{'X-CSRF':csrf,'Content-Type':'application/x-www-form-urlencoded'},body:body||''});
  return r.json();
}
document.querySelectorAll('button[data-check]').forEach(b=>b.addEventListener('click', async()=>{
  const out = document.getElementById('res-'+b.dataset.check+'-'+(b.dataset.for||''));
  out.className='result'; out.textContent='Testing…';
  try{ const j = await post('/api/check/'+b.dataset.check);
    out.className='result '+(j.ok?'ok':'err'); out.textContent=(j.ok?'✓ ':'✗ ')+j.message;}
  catch(e){ out.className='result err'; out.textContent='✗ The settings server did not answer.'; }
}));
document.querySelectorAll('button[data-toggle]').forEach(b=>b.addEventListener('click', ()=>{
  const i=document.getElementById(b.dataset.toggle); const hide=i.type==='password';
  i.type=hide?'text':'password'; b.textContent=hide?'Hide':'Show'; b.setAttribute('aria-pressed', hide);
}));
const find=document.getElementById('find-chat');
if(find){find.addEventListener('click', async()=>{
  const box=document.getElementById('chats'); box.textContent='Looking…';
  const j=await post('/api/telegram/chats'); box.textContent=j.message;
  (j.chats||[]).forEach(c=>{const btn=document.createElement('button'); btn.type='button';
    btn.textContent='Use '+c.id+(c.name?' ('+c.name+', '+c.type+')':'');
    btn.addEventListener('click', async()=>{const r=await post('/api/telegram/use-chat','chat_id='+encodeURIComponent(c.id));
      box.textContent=r.message; if(r.ok){document.getElementById('state-TELEGRAM_CHAT_ID').textContent='set · '+c.id;
      document.getElementById('key-TELEGRAM_CHAT_ID').value=c.id;}});
    box.appendChild(document.createElement('br')); box.appendChild(btn);});
});}
document.querySelectorAll('form').forEach(f=>f.addEventListener('input', ()=>{
  const s=f.querySelector('.dirty'); if(s) s.textContent='Unsaved changes';}));
"""


def _e(v) -> str:
    return escape("" if v is None else str(v), quote=True)


def messages(flash: dict | None) -> str:
    if not flash:
        return ""
    out = []
    for kind, title in (("err", "Not saved. Fix these first:"), ("warn", None), ("ok", None)):
        items = flash.get(kind) or []
        if not items:
            continue
        lis = "".join(f"<li>{_e(i)}</li>" for i in items)
        head = f"<strong>{_e(title)}</strong>" if title else ""
        out.append(f'<div class="msg {kind}" role="{"alert" if kind == "err" else "status"}">{head}<ul>{lis}</ul></div>')
    return "".join(out)


def field_html(doc, f: store.Field) -> str:
    fid = "f-" + f.key.replace(".", "-")
    value = store.display(doc, f)
    name = _e(f.key)
    dis = " disabled" if f.readonly else ""
    if f.kind == "select":
        def blocked(v: str) -> str:
            opt = catalog.get(f.component, v) if f.component else None
            return " disabled" if opt is not None and not opt.commercial_ok else ""

        opts = "".join(f'<option value="{_e(v)}"{" selected" if str(value) == v else ""}{blocked(v)}>{_e(lbl)}</option>'
                       for v, lbl in f.options)
        ctl = f'<select id="{fid}" name="{name}"{dis}>{opts}</select>'
    elif f.kind == "combo":
        dl = "".join(f'<option value="{_e(v)}">{_e(lbl)}</option>' for v, lbl in f.options)
        ctl = (f'<input type="text" id="{fid}" name="{name}" value="{_e(value)}" list="{fid}-list" spellcheck="false"{dis}>'
               f'<datalist id="{fid}-list">{dl}</datalist>')
    elif f.kind in {"textarea", "lines"}:
        rows = 4 if f.kind == "textarea" else min(14, max(4, str(value).count("\n") + 2))
        ctl = f'<textarea id="{fid}" name="{name}" rows="{rows}"{dis}>{_e(value)}</textarea>'
    elif f.kind == "bool":
        ctl = (f'<label class="row"><input type="checkbox" id="{fid}" name="{name}"{" checked" if value else ""}{dis}>'
               f' {"On" if value else "Off"}</label>')
    elif f.kind in {"days", "multi"}:
        opts = store.DAYS if f.kind == "days" else [v for v, _ in f.options]
        ctl = '<div class="checks">' + "".join(
            f'<label><input type="checkbox" name="{name}" value="{_e(o)}"{" checked" if o in value else ""}{dis}>'
            f"{_e(o)}</label>" for o in opts) + "</div>"
    elif f.kind in {"int", "float"}:
        step = "1" if f.kind == "int" else "any"
        lim = (f' min="{f.min:g}"' if f.min is not None else "") + (f' max="{f.max:g}"' if f.max is not None else "")
        ctl = f'<input type="number" id="{fid}" name="{name}" value="{_e(value)}" step="{step}"{lim}{dis}>'
    elif f.kind == "time":
        ctl = f'<input type="time" id="{fid}" name="{name}" value="{_e(value)}"{dis}>'
    else:
        ctl = f'<input type="text" id="{fid}" name="{name}" value="{_e(value)}"{dis}>'
    help_ = f'<div class="help">{_e(f.help)}</div>' if f.help else ""
    return (f'<div class="field"><div><label class="name" for="{fid}">{_e(f.label)}</label>{help_}</div>'
            f"<div>{ctl}</div></div>")


def section_form(doc, section: str, csrf: str, intro: str = "") -> str:
    fields = "".join(field_html(doc, f) for f in store.FIELDS if f.section == section)
    return (f'<form method="post" action="/save/section/{section}"><input type="hidden" name="csrf" value="{csrf}">'
            f'{intro}<div class="card">{fields}</div>'
            f'<div class="actions"><button class="primary" type="submit">Save {escape(store.SECTIONS[section].lower())}'
            f'</button><span class="dirty help"></span></div></form>')


def keys_tab(env: dict[str, str], csrf: str) -> str:
    cards = []
    for group, ks in keys.groups():
        rows = []
        for k in ks:
            val = env.get(k.name, "")
            kid = f"key-{k.name}"
            if k.required:
                badge = '<span class="badge req">needed now</span>' if k.phase == 1 else '<span class="badge">Phase 2</span>'
            else:
                badge = {1: '<span class="badge">optional</span>', 2: '<span class="badge">Phase 2</span>',
                         0: '<span class="badge">infrastructure</span>'}[k.phase]
            state = keys.mask(val) if k.secret else (f"set · {val}" if val else "not set")
            if k.secret:
                ctl = (f'<input type="password" id="{kid}" name="key.{k.name}" autocomplete="off" spellcheck="false" '
                       f'placeholder="{"Leave empty to keep the saved value" if val else "Paste here"}">'
                       f'<button type="button" data-toggle="{kid}" aria-pressed="false">Show</button>')
            else:
                ctl = (f'<input type="text" id="{kid}" name="key.{k.name}" value="{_e(val)}" autocomplete="off" '
                       f'spellcheck="false" placeholder="{_e(k.default)}">')
            extra = ""
            check = checks.KEY_CHECK.get(k.name)
            if check:
                label = "Send test message" if check == "telegram_send" else "Test"
                extra += f'<button type="button" data-check="{check}" data-for="{k.name}">{label}</button>'
            if k.name == "TELEGRAM_CHAT_ID":
                extra += '<button type="button" id="find-chat">Find my chat ID</button>'
            if val:
                extra += f'<label class="help"><input type="checkbox" name="clear.{k.name}"> clear</label>'
            link = f' · <a href="{_e(k.url)}" target="_blank" rel="noopener noreferrer">get it ↗</a>' if k.url else ""
            res = f'<div class="result" id="res-{check}-{k.name}" aria-live="polite"></div>' if check else ""
            chats = '<div class="result chats" id="chats" aria-live="polite"></div>' if k.name == "TELEGRAM_CHAT_ID" else ""
            rows.append(
                f'<div class="field"><div><label class="name" for="{kid}">{_e(k.label)}</label>{badge}'
                f'<div class="help">{_e(k.help)}{link}</div>'
                f'<div class="state{" set" if val else ""}" id="state-{k.name}">{_e(state)}</div></div>'
                f'<div><div class="row">{ctl}{extra}</div>{res}{chats}</div></div>')
        cards.append(f'<div class="card"><h3>{_e(group)}</h3>{"".join(rows)}</div>')
    return (f'<form method="post" action="/save/keys" autocomplete="off"><input type="hidden" name="csrf" value="{csrf}">'
            f'{"".join(cards)}<div class="actions"><button class="primary" type="submit">Save keys</button>'
            '<span class="dirty help"></span></div></form>')


def status_tab(cfg: dict, env: dict[str, str], spend: str) -> str:
    missing = [k.label for k in keys.required(1) if not env.get(k.name)]
    conflicts = choices.conflicts(cfg.get("choices", {}))
    decisions = [d["summary"] for d in cfg.get("open_decisions", [])]
    tools = checks.tools_check()

    def items(xs, empty):
        return "<ul>" + "".join(f"<li>{_e(x)}</li>" for x in xs) + "</ul>" if xs else f"<p>{_e(empty)}</p>"

    tests = "".join(f'<div class="row test"><button type="button" data-check="{c}" data-for="status">'
                    f'Test {lbl}</button><div class="result" id="res-{c}-status" aria-live="polite"></div></div>'
                    for c, lbl in (("anthropic", "Claude"), ("telegram", "Telegram bot"), ("youtube", "YouTube"),
                                   ("pexels", "Pexels"), ("pixabay", "Pixabay"), ("ollama", "local model")))
    return (f'<div class="card"><h3>Phase 1 keys</h3>{items(missing, "All Phase 1 keys are saved.")}</div>'
            f'<div class="card"><h3>Choice conflicts</h3>{items(conflicts, "None.")}</div>'
            f'<div class="card"><h3>Open decisions</h3>{items(decisions, "None.")}</div>'
            f'<div class="card"><h3>This machine</h3><dl class="status"><dt>Tools</dt><dd>{_e(tools.message)}</dd>'
            f"<dt>Claude spend</dt><dd>{_e(spend)}</dd><dt>Brand</dt><dd>{_e(cfg['brand']['name'])} "
            f"{_e(cfg['brand']['youtube_handle'])}</dd></dl></div>"
            f'<div class="card"><h3>Connection tests</h3><p class="help">These use the saved values. The YouTube '
            f"test uses 1 quota unit.</p>{tests}</div>"
            '<div class="card"><h3>After changing settings</h3><p>The running services read keys and settings '
            "at start-up. Apply changes with <code>make restart</code> (or "
            "<code>docker compose up -d --force-recreate pipeline bot</code>).</p></div>")


def _option_row(o) -> str:
    badges = ""
    if o.recommended:
        badges += ' <span class="badge">recommended</span>'
    if o.status == "phase2":
        badges += ' <span class="badge">Phase 2</span>'
    if not o.commercial_ok:
        badges += ' <span class="badge req">not allowed</span>'
    parts = [f"<code>{_e(o.key)}</code>"] if o.key else []
    if o.url:
        parts.append(f'<a href="{_e(o.url)}" target="_blank" rel="noopener noreferrer">site ↗</a>')
    key = " · ".join(parts) or "—"
    cls = ' class="blocked"' if not o.commercial_ok else ""
    return (f"<tr{cls}><td><strong>{_e(o.name)}</strong>{badges}<div class=help>{_e(o.notes)}</div></td>"
            f"<td>{_e(o.cost)}</td><td>{_e(o.licence)}</td><td>{key}</td></tr>")


def providers_tab(doc, cfg: dict, csrf: str) -> str:
    est = catalog.estimate(cfg)
    rows = "".join(
        f"<tr><td>{_e(c)}</td><td>{_e(choice)}</td><td class=num>"
        f"{'—' if usd is None else ('free' if usd == 0 else f'${usd:,.2f}')}</td><td class=help>{_e(note)}</td></tr>"
        for c, choice, usd, note in est["rows"])
    total = f"${est['total']:,.2f}" + (" + voice actors" if est["has_unknown"] else "")
    budget = cfg["llm"]["monthly_budget_usd"]
    over = est["total"] > budget or est["has_unknown"]
    cost = (f'<div class="card"><h3>Estimated monthly cost</h3><p class="help">At {est["videos_per_month"]} videos a month, '
            f'with the settings below. Budget: ${budget:g}.</p><div class="table"><table><thead><tr><th>Step</th>'
            f'<th>Using</th><th class=num>Per month</th><th></th></tr></thead><tbody>{rows}</tbody><tfoot><tr>'
            f'<th colspan=2>Total</th><th class="num{" over" if over else ""}">{_e(total)}</th><th></th></tr></tfoot>'
            "</table></div></div>")
    presets = "".join(
        f'<form method="post" action="/preset/{name}" class="preset"><input type="hidden" name="csrf" value="{csrf}">'
        f'<div><strong>{_e(p["label"])}</strong><div class="help">{_e(p["summary"])}</div></div>'
        f'<button type="submit">Apply</button></form>' for name, p in catalog.PRESETS.items())
    presets = (f'<div class="card"><h3>One-click presets</h3>{presets}<p class="help">A preset only changes the '
               "provider settings below; review them, then press Save if you tweak anything.</p></div>")
    groups = []
    for comp, title in catalog.COMPONENTS.items():
        items = "".join(_option_row(o) for o in catalog.options(comp))
        groups.append(f"<details><summary>{_e(title)}</summary><div class=table><table><thead><tr><th>Option</th>"
                      f"<th>Cost</th><th>Licence</th><th>Key</th></tr></thead><tbody>{items}</tbody></table></div></details>")
    cat = (f'<div class="card"><h3>Every option, with cost and licence</h3>{"".join(groups)}'
           '<p class="help">Options marked “not allowed” have non-commercial licences, which a monetised channel '
           "can't use. They can't be selected.</p></div>")
    return cost + presets + section_form(doc, "providers", csrf) + cat


NAV = [("keys", "API keys"), ("choices", "Your choices"), ("channel", "Channel & niche"),
       ("schedule", "Schedule & cadence"), ("content", "Content format"), ("research", "Research & trends"),
       ("models", "Models & budget"), ("providers", "Cost & providers"), ("media", "Voice & media"), ("advanced", "Advanced (YAML)"),
       ("status", "Status & tests")]


def render(*, doc, cfg: dict, env: dict[str, str], raw_yaml: str, csrf: str, nonce: str, tab: str,
           flash: dict | None, spend: str) -> str:
    missing = len([k for k in keys.required(1) if not env.get(k.name)])
    nav = "".join(f'<a href="?tab={t}" data-tab="{t}"{" aria-current=page" if t == tab else ""}>{_e(lbl)}'
                  + (f'<span class="count" title="{missing} required keys missing">{missing}</span>'
                     if t == "keys" and missing else "") + "</a>" for t, lbl in NAV)
    conflicts = choices.conflicts(cfg.get("choices", {}))
    choice_intro = ('<div class="msg warn"><strong>These answers conflict:</strong><ul>'
                    + "".join(f"<li>{_e(c)}</li>" for c in conflicts) + "</ul></div>") if conflicts else ""
    choice_intro += ('<p class="lead">Changing Q5, Q6 or Q7 also updates the cadence, video length or budget it '
                     "implies. You'll see exactly what changed after saving.</p>")
    tabs = {
        "keys": ("API keys", "Saved to <code>.env</code> on this machine with owner-only permissions. Saved secrets "
                 "are never shown again: leave a box empty to keep the current value, or tick “clear” to remove it.",
                 keys_tab(env, csrf)),
        "choices": ("Your choices", "Your answers to the setup questions.", section_form(doc, "choices", csrf, choice_intro)),
        "channel": ("Channel & niche", "What the channel is, and how strictly ideas must fit it (rule 1).",
                    section_form(doc, "channel", csrf)),
        "schedule": ("Schedule & cadence", "Hard caps of 1 long-form and 2 Shorts per day can't be raised (rule 8).",
                     section_form(doc, "schedule", csrf)),
        "content": ("Content format", "Length and pacing targets the script checker enforces.",
                    section_form(doc, "content", csrf)),
        "research": ("Research & trends", "Sources, trend feeds, YouTube quota and idea scoring.",
                     section_form(doc, "research", csrf)),
        "models": ("Models & budget", "Which model does what, and the spending limits.", section_form(doc, "models", csrf)),
        "media": ("Voice & media", "Audio clean-up, transcription and music.", section_form(doc, "media", csrf)),
        "providers": ("Cost & providers", "Free and low-cost alternatives for every step, what they cost, and "
                      "whether their licence allows a monetised channel.", providers_tab(doc, cfg, csrf)),
        "advanced": ("Advanced: config.yaml", "Every setting, including visual styles and variation lists. "
                     "Validated before saving; comments are kept.",
                     f'<form method="post" action="/save/yaml"><input type="hidden" name="csrf" value="{csrf}">'
                     f'<label class="help" for="yaml">config.yaml</label>'
                     f'<textarea class="yaml" id="yaml" name="yaml" spellcheck="false">{_e(raw_yaml)}</textarea>'
                     '<div class="actions"><button class="primary" type="submit">Validate and save config.yaml</button>'
                     '<span class="dirty help"></span></div></form>'),
        "status": ("Status & tests", "What's still missing, and whether each service answers.", status_tab(cfg, env, spend)),
    }
    sections = "".join(
        f'<section class="tab{" active" if t == tab else ""}" id="tab-{t}" aria-labelledby="h-{t}">'
        f'<h2 id="h-{t}">{_e(title)}</h2><p class="lead">{lead}</p>'
        f'{messages(flash) if t == tab else ""}{body}</section>'
        for t, (title, lead, body) in tabs.items())
    return f"""<!doctype html>
<html lang="en" class="no-js"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="csrf" content="{csrf}"><title>Pipeline Settings</title>
<style nonce="{nonce}">{CSS}</style></head>
<body data-tab="{_e(tab)}"><header><h1>{_e(cfg['brand']['name'])}: settings</h1>
<span class="sub">Local only · saves to config.yaml and .env on this machine</span></header>
<div class="layout"><nav aria-label="Settings sections">{nav}</nav><main>{sections}</main></div>
<script nonce="{nonce}">{JS}</script></body></html>"""
