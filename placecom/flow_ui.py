"""The connected-columns view shared by the Target companies and My paths pages: cards in
columns, and clicking a card lights up what it connects to and shows its details. Built as one
HTML block, so tracing connections needs no round trip to the app."""
import json

TEMPLATE = """
<style>
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:#1f1f1f}
.fl{display:grid;grid-template-columns:repeat(__N__,minmax(0,1fr));gap:10px;align-items:start}
.h{font-size:12px;color:#6b6b6b;margin:0 0 6px;font-weight:600}
.cd{background:#fff;border:1px solid #e3e1da;border-radius:8px;padding:7px 9px;margin-bottom:7px;font-size:12.5px;line-height:1.35;cursor:pointer;transition:opacity .15s,background .15s}
.cd b{display:block;font-weight:600;word-break:break-word}
.cd span{color:#6b6b6b;font-size:11.5px}
.cd.co{background:#f4f2ec;border-color:#d9d5c9;text-align:center;padding:12px}
.cd.on{border-color:#2f6fb3;background:#eef4fb}
.cd.dim{opacity:.28}
.empty{font-size:12px;color:#8a8a8a}
#d{margin-top:10px;border-top:1px solid #e3e1da;padding-top:8px;font-size:13px;line-height:1.5}
#d b{font-weight:600}
#d a{color:#2f6fb3}
</style>
<div class="fl" id="fl"></div>
<div id="d"></div>
<script>
const D = __DATA__;
const HINT = "Click any card to trace its connections and see its details. Click it again to reset.";
const byId = {};
const fl = document.getElementById("fl");
D.cols.forEach((col, i) => {
  const box = document.createElement("div");
  const h = document.createElement("p"); h.className = "h"; h.textContent = D.heads[i]; box.appendChild(h);
  if (!col.length && D.empty[i]) { const e = document.createElement("div"); e.className = "empty"; e.textContent = D.empty[i]; box.appendChild(e); }
  col.forEach(n => {
    const el = document.createElement("div");
    el.className = n.center ? "cd co" : "cd";
    const t = document.createElement("b"); t.textContent = n.title; el.appendChild(t);
    if (n.sub) { const s = document.createElement("span"); s.textContent = n.sub; el.appendChild(s); }
    el.addEventListener("click", () => pick(n.id));
    byId[n.id] = {n: n, el: el};
    box.appendChild(el);
  });
  fl.appendChild(box);
});
let cur = null;
function show(n) {
  const d = document.getElementById("d"); d.textContent = "";
  if (!n) { const e = document.createElement("span"); e.className = "empty"; e.textContent = HINT; d.appendChild(e); return; }
  const t = document.createElement("b"); t.textContent = n.title; d.appendChild(t);
  n.lines.forEach(l => { const p = document.createElement("div"); p.textContent = l; d.appendChild(p); });
  n.urls.forEach(u => { const p = document.createElement("div"); const a = document.createElement("a"); a.href = u.href; a.target = "_blank"; a.rel = "noopener"; a.textContent = u.label; p.appendChild(a); d.appendChild(p); });
}
function pick(id) {
  const all = Object.values(byId);
  if (cur === id) { all.forEach(x => x.el.classList.remove("on", "dim")); cur = null; show(null); return; }
  cur = id;
  const lit = new Set([id].concat(byId[id].n.links));
  all.forEach(x => { const on = lit.has(x.n.id); x.el.classList.toggle("on", on); x.el.classList.toggle("dim", !on); });
  show(byId[id].n);
}
show(null);
</script>
"""


def _text(v) -> str:
    return "" if v is None else str(v)


class Flow:
    """Columns of cards with connections. add() cards, link() pairs, then html()."""

    def __init__(self, heads: list[str], empty: list[str]):
        self.heads, self.empty, self.nodes = heads, empty, {}

    def add(self, col: int, nid: str, title, sub="", lines=(), urls=(),
            center: bool = False) -> None:
        self.nodes[nid] = {
            "col": col, "id": nid, "title": _text(title), "sub": _text(sub),
            "lines": [_text(l) for l in lines if _text(l)],
            "urls": [u for u in urls if _text(u.get("href")).startswith(("http://", "https://"))],
            "center": center, "links": set()}

    def link(self, a: str, b: str) -> None:
        if a in self.nodes and b in self.nodes and a != b:
            self.nodes[a]["links"].add(b)
            self.nodes[b]["links"].add(a)

    def html(self) -> tuple[str, int]:
        cols = [[] for _ in self.heads]
        for n in self.nodes.values():
            cols[n["col"]].append({**n, "links": sorted(n["links"])})
        data = json.dumps({"cols": cols, "heads": self.heads,
                           "empty": self.empty}).replace("</", "<\\/")
        tallest = max(3, max((len(c) for c in cols), default=0))
        page = TEMPLATE.replace("__N__", str(len(self.heads))).replace("__DATA__", data)
        return page, 90 + 66 * tallest + 160