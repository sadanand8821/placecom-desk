"""Shared pieces for list pages built from composed rows (competitions, programmes)."""
import streamlit as st

from . import ui

ROW_CSS = """
<style>
.rw-date{display:flex;flex-direction:column;line-height:1;padding-top:.1rem;}
.rw-date b{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.8rem;font-weight:700;
color:var(--ink);font-variant-numeric:tabular-nums;}
.rw-date em{font-style:normal;font-size:.72rem;color:var(--muted);margin-top:.28rem;}
.rw-date.urgent b{color:var(--fall);}
.rw-date.past b{color:var(--muted);}
.rw-date.soft b{font-size:1.3rem;color:var(--muted);}
.rw-main .t{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.1rem;font-weight:600;
line-height:1.3;color:var(--ink);margin-bottom:.12rem;}
.rw-main .w{color:var(--muted);font-size:.92rem;margin-bottom:.4rem;}
.rw-tags span{display:inline-block;font-size:.75rem;line-height:1.55;padding:0 .55rem;margin:0 .3rem .2rem 0;
border:1px solid var(--rule);border-radius:999px;background:#fff;color:var(--ink);}
.rw-tags span.good{border-color:var(--rise);color:var(--rise);}
.rw-tags span.warn{border-color:var(--fall);color:var(--fall);}
.rw-tags span.new{background:var(--mark);border-color:var(--mark);}
.rw-tags span.soft{color:var(--muted);}
.rw-facts{font-size:.85rem;color:var(--muted);line-height:1.6;font-variant-numeric:tabular-nums;}
.rw-facts b{color:var(--ink);font-weight:600;}
.rw-rule{border-bottom:1px solid var(--rule);margin:.5rem 0 .6rem;}
.rw-group{display:flex;align-items:baseline;gap:.6rem;margin:1.7rem 0 .5rem;}
.rw-group b{font-family:'Familjen Grotesk','Public Sans',sans-serif;font-size:1.05rem;font-weight:600;
color:var(--ink);}
.rw-group span{font-size:.85rem;color:var(--muted);}
</style>
"""


def inject() -> None:
    st.markdown(ROW_CSS, unsafe_allow_html=True)


def group(title: str, note: str = "") -> None:
    st.markdown(f'<div class="rw-group"><b>{ui.esc(title)}</b><span>{ui.esc(note)}</span></div>',
                unsafe_allow_html=True)


def date_block(big: str, small: str, cls: str = "") -> str:
    return f'<div class="rw-date {cls}"><b>{ui.esc(big)}</b><em>{ui.esc(small)}</em></div>'


def main_block(title: str, where: str, tags: list[tuple[str, str]]) -> str:
    chips = "".join(f'<span class="{c}">{ui.esc(t)}</span>' for t, c in tags if t)
    return (f'<div class="rw-main"><div class="t">{ui.esc(ui.clean(title))}</div>'
            f'<div class="w">{ui.esc(where)}</div><div class="rw-tags">{chips}</div></div>')


def facts_block(lines: list[str]) -> str:
    """Lines may contain <b>; everything else must already be escaped."""
    return '<div class="rw-facts">' + "<br>".join(l for l in lines if l) + "</div>"


def row(left: str, main: str, facts: str, label: str, key: str, on_click, args,
        primary: bool = False) -> None:
    a, b, c, d = st.columns([0.85, 5.3, 1.7, 1.0], vertical_alignment="center")
    a.markdown(left, unsafe_allow_html=True)
    b.markdown(main, unsafe_allow_html=True)
    c.markdown(facts, unsafe_allow_html=True)
    d.button(label, key=key, on_click=on_click, args=args,
             type="primary" if primary else "secondary", width="stretch")
    st.markdown('<div class="rw-rule"></div>', unsafe_allow_html=True)


def paging(size_key: str, sig_key: str, signature: str, step: int = 20) -> int:
    if st.session_state.get(sig_key) != signature:
        st.session_state[sig_key], st.session_state[size_key] = signature, step
    return st.session_state.get(size_key, step)


def more_button(size_key: str, remaining: int, key: str, step: int = 20) -> None:
    if remaining > 0:
        def grow():
            st.session_state[size_key] = st.session_state.get(size_key, step) + step
        st.button(f"Show {min(step, remaining)} more of {remaining}", on_click=grow, key=key)
