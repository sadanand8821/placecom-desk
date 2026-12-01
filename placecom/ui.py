"""Design system for the dashboard, plus shared table helpers."""
import html as _html

import pandas as pd
import streamlit as st

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Familjen+Grotesk:wght@500;600;700&family=Public+Sans:wght@400;500;600&display=swap');
:root{--ledger:#F2F5F8;--ink:#15233A;--muted:#5B6B7F;--rule:#C9D3DE;--mark:#FFE36E;
--rise:#1E7A4C;--fall:#B3412E;--track:#E3E9EF;}
.stApp{background:var(--ledger);color:var(--ink);}
.stApp p,.stApp li,.stApp label,.stApp input,.stApp textarea,.stApp button,.stApp .ledger{
font-family:'Public Sans',system-ui,sans-serif;}
.stApp h1,.stApp h2,.stApp h3{font-family:'Familjen Grotesk','Public Sans',sans-serif;
color:var(--ink);letter-spacing:-.012em;}
.stApp h1{font-size:2.6rem;font-weight:700;line-height:1.1;}
.stApp h2{font-size:1.45rem;font-weight:600;margin-top:2.4rem;}
.stApp h3{font-size:1.1rem;font-weight:600;}
header[data-testid="stHeader"]{background:transparent;}
[data-testid="stSidebar"]{background:#E9EEF3;border-right:1px solid var(--rule);}
.lead{font-size:1.32rem;line-height:1.6;max-width:62ch;margin:.5rem 0 1.4rem;color:var(--ink);}
.quiet{color:var(--muted);font-size:.92rem;max-width:70ch;}
.mark{background-image:linear-gradient(100deg,transparent .6%,var(--mark) 2%,var(--mark) 97%,transparent 99%);
background-repeat:no-repeat;background-size:100% 78%;background-position:0 70%;padding:0 .18em;
-webkit-box-decoration-break:clone;box-decoration-break:clone;}
.mark.draw{background-size:0% 78%;animation:mark-in .7s cubic-bezier(.3,.7,.2,1) .25s forwards;}
@keyframes mark-in{to{background-size:100% 78%;}}
@media (prefers-reduced-motion:reduce){.mark.draw{animation:none;background-size:100% 78%;}}
.ledger{margin:.2rem 0 1.2rem;font-variant-numeric:tabular-nums;}
.ledger .lrow{display:grid;grid-template-columns:var(--cols);gap:.9rem;align-items:center;
padding:.62rem 0;border-bottom:1px solid var(--rule);}
.ledger .lhead{color:var(--muted);font-size:.82rem;padding:.25rem 0;}
.ledger .lrow>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.ledger .strong{font-weight:600;}
.ledger .lrow>span.wrap{white-space:normal;overflow:visible;line-height:1.45;}
.late{color:var(--fall);font-weight:600;}
:root{--part:#C9A227;}
.chips{margin:.2rem 0 .9rem;}
.chip{display:inline-block;padding:.2rem .65rem;margin:0 .35rem .4rem 0;border:1px solid var(--rule);
border-radius:999px;font-size:.86rem;background:#fff;line-height:1.35;}
.chip.domain{background:#EAF1F8;border-color:#B7C9DC;}
.chip.lead{border-color:var(--ink);}
.meter{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--track);
margin:.5rem 0 .35rem;max-width:560px;}
.meter i{display:block;height:100%;}
.meter .have{background:var(--rise);}
.meter .partial{background:var(--part);}
.meter .gap{background:var(--fall);}
.meter .rest{background:transparent;}
.rolehead h2{font-size:2rem;line-height:1.15;margin:.6rem 0 .2rem;}
.rolehead p{color:var(--muted);margin:0 0 1rem;}
.summary{font-size:1.08rem;line-height:1.62;max-width:68ch;margin:.6rem 0 1rem;}
.reqs h4{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1rem;margin:1.2rem 0 .3rem;color:var(--ink);}
.req{border-left:3px solid var(--rule);padding:.4rem 0 .5rem .9rem;margin:.3rem 0;max-width:72ch;}
.req.have{border-color:var(--rise);}
.req.partial{border-color:var(--part);}
.req.gap{border-color:var(--fall);}
.req b{display:block;font-weight:600;margin-bottom:.15rem;}
.req span{color:var(--muted);font-size:.94rem;line-height:1.5;}
.how{color:var(--muted);font-size:.92rem;line-height:1.5;margin:-.35rem 0 .8rem 1.9rem;max-width:68ch;}
.steps{display:flex;gap:1rem;flex-wrap:wrap;margin:.6rem 0 1rem;}
.step{flex:1 1 170px;border-top:3px solid var(--ink);padding-top:.55rem;}
.step em{font-style:normal;color:var(--muted);font-size:.82rem;}
.step b{display:block;margin:.15rem 0 .2rem;}
.step span{color:var(--muted);font-size:.9rem;line-height:1.45;}
.quote{border-left:3px solid var(--ink);padding:.45rem .9rem;background:#fff;max-width:68ch;margin:.4rem 0 .6rem;line-height:1.5;}
.ledger .soft{color:var(--muted);}
.bar{display:block;height:6px;background:var(--track);border-radius:3px;}
.bar i{display:block;height:100%;border-radius:3px;background:var(--rise);}
.bar.fall i{background:var(--fall);}
.delta{font-weight:600;}
.delta.rise{color:var(--rise);}
.delta.fall{color:var(--fall);}
.day{color:var(--muted);font-size:.9rem;margin:1.2rem 0 0;}
.empty{border-left:3px solid var(--rule);padding:.35rem 0 .35rem .9rem;color:var(--muted);max-width:62ch;}
@media (max-width:760px){
.ledger .lrow{grid-template-columns:1fr auto !important;}
.ledger .opt{display:none;}
.stApp h1{font-size:2rem;}}
"""


def inject_css() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def esc(text) -> str:
    return _html.escape("" if text is None else str(text))


def first_name(full: str) -> str:
    parts = [p for p in str(full).replace("Dr.", "").split() if p]
    return parts[0] if parts else str(full)


def mark(text) -> str:
    """A highlighter mark for something that changed. Draws in once per session."""
    cls = "mark" if st.session_state.get("_marks_drawn") else "mark draw"
    return f'<span class="{cls}">{esc(text)}</span>'


def prose(html_text: str, cls: str = "lead") -> None:
    st.markdown(f'<p class="{cls}">{html_text}</p>', unsafe_allow_html=True)


def quiet(text: str) -> None:
    prose(esc(text), "quiet")


def empty(text: str) -> None:
    st.markdown(f'<div class="empty">{esc(text)}</div>', unsafe_allow_html=True)


def day(text: str) -> None:
    st.markdown(f'<div class="day">{esc(text)}</div>', unsafe_allow_html=True)


def bar(fraction: float, kind: str = "rise") -> str:
    pct = max(3, min(100, round(fraction * 100)))
    cls = "bar fall" if kind == "fall" else "bar"
    return f'<span class="{cls}"><i style="width:{pct}%"></i></span>'


def delta(n: int) -> str:
    kind = "fall" if n < 0 else "rise"
    sign = "+" if n > 0 else "\u2212" if n < 0 else ""
    return f'<span class="delta {kind}">{sign}{abs(int(n))}</span>'


def ledger(rows: list, cols: str, header: list | None = None) -> None:
    """Rows on hairlines. A cell is HTML, or (HTML, extra classes)."""
    def cell(c):
        html_, cls = c if isinstance(c, tuple) else (c, "")
        return f'<span class="{cls}">{html_}</span>'
    head = ""
    if header:
        head = ('<div class="lrow lhead">'
                + "".join(f"<span>{esc(h)}</span>" for h in header) + "</div>")
    body = "".join('<div class="lrow">' + "".join(cell(c) for c in r) + "</div>"
                   for r in rows)
    st.markdown(f'<div class="ledger" style="--cols:{cols}">{head}{body}</div>',
                unsafe_allow_html=True)


def choice(label: str, options: list[str], default: str, key: str) -> str:
    if hasattr(st, "segmented_control"):
        value = st.segmented_control(label, options, default=default, key=key,
                                     label_visibility="collapsed")
        return value or default
    return st.radio(label, options, index=options.index(default), key=key,
                    horizontal=True, label_visibility="collapsed")


# ---------- table helpers used by the older dashboard ----------

def search_box(df: pd.DataFrame, columns: list[str], key: str,
               label: str = "Search") -> pd.DataFrame:
    term = st.text_input(label, key=f"q-{key}", placeholder="type to filter")
    if not term:
        return df
    mask = pd.Series(False, index=df.index)
    for col in columns:
        if col in df:
            mask |= df[col].astype(str).str.contains(term, case=False, na=False)
    found = df[mask]
    st.caption(f"{len(found)} of {len(df)} match “{term}”.")
    return found


def paginate(df: pd.DataFrame, key: str, default_size: int = 25) -> pd.DataFrame:
    if df.empty:
        return df
    sizes = [10, 25, 50, 100]
    c1, c2, c3 = st.columns([1, 2, 3])
    size = c1.selectbox("Rows", sizes, index=sizes.index(default_size), key=f"size-{key}")
    pages = max(1, (len(df) + size - 1) // size)
    state = f"page-{key}"
    st.session_state.setdefault(state, 1)
    st.session_state[state] = min(st.session_state[state], pages)
    if pages > 1:
        page = c2.number_input("Page", 1, pages, st.session_state[state], key=f"num-{key}")
        st.session_state[state] = int(page)
    else:
        page = 1
    start = (int(page) - 1) * size
    end = min(start + size, len(df))
    c3.caption(f"Showing {start + 1} to {end} of {len(df)}, page {int(page)} of {pages}")
    return df.iloc[start:end]


# ---------- text clean-up and brief components ----------

import re as _re

_CHARS = {"\u2011": "-", "\u2010": "-", "\u00a0": " ", "\u202f": " ", "\u2009": " "}
_LEAKS = [r"\(?\b\d+\s+months?\s+(?:of\s+)?(?:total\s+)?experience[^.;)]*\)?",
          r",?\s*primary function [A-Z][A-Za-z &]+"]


def clean(text) -> str:
    """Normalises model text: odd hyphens and spaces, and leaked field names."""
    s = "" if text is None else str(text)
    for bad, good in _CHARS.items():
        s = s.replace(bad, good)
    for pattern in _LEAKS:
        s = _re.sub(pattern, "", s, flags=_re.I)
    s = _re.sub(r"\(\s*\)", "", s)
    s = _re.sub(r"\s+([,.;:])", r"\1", s)
    return _re.sub(r"\s{2,}", " ", s).strip()


def chips(items, cls: str = "") -> None:
    items = [clean(i) for i in items if clean(i)]
    if items:
        st.markdown('<div class="chips">' + "".join(
            f'<span class="chip {cls}">{esc(i)}</span>' for i in items) + "</div>",
            unsafe_allow_html=True)


def meter(parts) -> None:
    """parts: [(amount, css class)], drawn as one segmented bar."""
    total = sum(max(0, n) for n, _ in parts) or 1
    segments = "".join(f'<i class="{cls}" style="width:{100 * n / total:.1f}%"></i>'
                       for n, cls in parts if n > 0)
    st.markdown(f'<div class="meter">{segments}</div>', unsafe_allow_html=True)


def role_header(title: str, line: str) -> None:
    st.markdown(f'<div class="rolehead"><h2>{esc(clean(title))}</h2><p>{esc(line)}</p></div>',
                unsafe_allow_html=True)


def summary(text: str) -> None:
    st.markdown(f'<p class="summary">{esc(clean(text))}</p>', unsafe_allow_html=True)


def req_group(heading: str, status: str, items) -> None:
    body = "".join(f'<div class="req {status}"><b>{esc(clean(r["requirement"]))}</b>'
                   f'<span>{esc(clean(r["evidence"]))}</span></div>' for r in items)
    st.markdown(f'<div class="reqs"><h4>{esc(heading)} ({len(items)})</h4>{body}</div>',
                unsafe_allow_html=True)


def how(text: str) -> None:
    st.markdown(f'<div class="how">{esc(clean(text))}</div>', unsafe_allow_html=True)


def steps(stages) -> None:
    cells = "".join(f'<div class="step"><em>Stage {n}</em><b>{esc(clean(s.get("name")))}</b>'
                    f'<span>{esc(clean(s.get("what")))}</span></div>'
                    for n, s in enumerate(stages, 1))
    st.markdown(f'<div class="steps">{cells}</div>', unsafe_allow_html=True)


def quote(text: str) -> None:
    st.markdown(f'<div class="quote">{esc(clean(text))}</div>', unsafe_allow_html=True)
