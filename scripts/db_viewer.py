"""Локальная живая читалка SQLite-баз проекта.

Запуск:  .venv\\Scripts\\python.exe scripts\\db_viewer.py
Открыть: http://127.0.0.1:8765/

Только чтение: соединение открывается в режиме mode=ro, страница сама
перечитывает данные раз в несколько секунд. Ничего не пишет в базы.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DBS = [ROOT / "data" / "pipeline.db", ROOT / "data" / "clients.db"]
MAX_ROWS = 500

PAGE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SQLite · inbox-pipeline</title>
<style>
  :root {
    --bg: #f6f5f2; --panel: #ffffff; --ink: #1c1b19; --muted: #6f6a62;
    --line: #e2ded6; --line-strong: #cfc9be; --accent: #2f6f5e; --accent-soft: #e7f0ec;
    --warn: #8a5a12; --warn-soft: #fbf1dd; --code: #f3f1ec;
    --mono: "Cascadia Code", "JetBrains Mono", Consolas, ui-monospace, monospace;
    --sans: "Segoe UI", system-ui, -apple-system, sans-serif;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #131412; --panel: #1b1d1a; --ink: #eae7e1; --muted: #9a948a;
      --line: #2c2f2a; --line-strong: #3d413a; --accent: #7fbfa8; --accent-soft: #22322c;
      --warn: #d9b06a; --warn-soft: #322a1b; --code: #242723;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--ink);
    font: 14px/1.45 var(--sans);
  }
  header {
    position: sticky; top: 0; z-index: 20;
    display: flex; flex-wrap: wrap; align-items: center; gap: 12px;
    padding: 12px 20px; background: var(--panel);
    border-bottom: 1px solid var(--line);
  }
  h1 { font-size: 15px; margin: 0; font-weight: 650; letter-spacing: .01em; }
  h1 span { color: var(--muted); font-weight: 400; }
  .dot {
    width: 8px; height: 8px; border-radius: 50%; background: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft); flex: none;
  }
  .dot.off { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
  .meta { color: var(--muted); font-size: 12px; font-family: var(--mono); }
  .grow { flex: 1 1 auto; }
  button {
    font: inherit; font-size: 12px; color: var(--ink); background: transparent;
    border: 1px solid var(--line-strong); border-radius: 6px; padding: 4px 10px;
    cursor: pointer;
  }
  button:hover { border-color: var(--accent); color: var(--accent); }
  button[aria-pressed="false"] { color: var(--muted); border-style: dashed; }
  nav { display: flex; flex-wrap: wrap; gap: 6px; padding: 10px 20px 0; }
  nav .dbname {
    width: 100%; font: 600 11px/1 var(--mono); letter-spacing: .08em;
    text-transform: uppercase; color: var(--muted); margin: 8px 0 2px;
  }
  nav .dbname:first-child { margin-top: 0; }
  .chip {
    background: var(--panel); border: 1px solid var(--line); border-radius: 999px;
    padding: 5px 12px; font-size: 13px; color: var(--ink); cursor: pointer;
    display: inline-flex; align-items: center; gap: 7px;
  }
  .chip b { font-weight: 600; }
  .chip small {
    font-family: var(--mono); font-size: 11px; color: var(--muted);
    background: var(--code); border-radius: 999px; padding: 1px 6px;
  }
  .chip[aria-current="true"] { background: var(--accent); border-color: var(--accent); color: #fff; }
  .chip[aria-current="true"] small { background: rgba(255,255,255,.18); color: #fff; }
  main { padding: 16px 20px 40px; }
  .bar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 10px; }
  .bar h2 { font-size: 14px; margin: 0; font-weight: 650; font-family: var(--mono); }
  .bar .note { color: var(--muted); font-size: 12px; }
  input[type=search] {
    font: inherit; font-size: 13px; color: var(--ink); background: var(--panel);
    border: 1px solid var(--line-strong); border-radius: 6px; padding: 5px 10px;
    min-width: 220px;
  }
  input[type=search]:focus { outline: 2px solid var(--accent-soft); border-color: var(--accent); }
  .tablewrap {
    background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
    overflow: auto; max-height: calc(100vh - 230px);
  }
  table { border-collapse: separate; border-spacing: 0; width: 100%; font-size: 13px; }
  th, td {
    text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--line);
    vertical-align: top; white-space: nowrap;
  }
  th {
    position: sticky; top: 0; z-index: 2; background: var(--panel);
    font: 600 11px/1.4 var(--mono); letter-spacing: .04em; text-transform: uppercase;
    color: var(--muted); border-bottom: 1px solid var(--line-strong);
  }
  th em { font-style: normal; color: var(--line-strong); font-weight: 400; margin-left: 4px; }
  tbody tr { cursor: pointer; }
  tbody tr:hover td { background: var(--accent-soft); }
  tbody tr[aria-selected="true"] td { background: var(--accent-soft); }
  tbody tr:last-child td { border-bottom: 0; }
  td { max-width: 300px; }
  td .cell {
    max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  td.num { font-family: var(--mono); text-align: right; }
  td.null { color: var(--line-strong); font-style: italic; }
  td.bad { color: var(--warn); }
  aside {
    position: fixed; top: 0; right: 0; bottom: 0; width: min(520px, 100vw);
    background: var(--panel); border-left: 1px solid var(--line-strong);
    transform: translateX(100%); transition: transform .18s ease;
    display: flex; flex-direction: column; z-index: 40;
  }
  aside[data-open="true"] { transform: none; box-shadow: -20px 0 60px rgba(0,0,0,.12); }
  aside header { position: static; border-bottom: 1px solid var(--line); }
  aside .body { overflow: auto; padding: 14px 18px 40px; }
  .field { margin-bottom: 14px; }
  .field .k {
    font: 600 11px/1.4 var(--mono); letter-spacing: .04em; text-transform: uppercase;
    color: var(--muted); margin-bottom: 3px;
  }
  .field .v { overflow-wrap: anywhere; }
  .field pre {
    margin: 0; font: 12px/1.5 var(--mono); background: var(--code);
    border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px;
    white-space: pre-wrap; overflow-wrap: anywhere;
  }
  .empty { padding: 40px 20px; color: var(--muted); text-align: center; }
  .pulse { animation: pulse 1s ease; }
  @keyframes pulse { from { opacity: .35 } to { opacity: 1 } }
</style>
</head>
<body>
<header>
  <span class="dot" id="dot"></span>
  <h1>SQLite <span>· inbox-pipeline · только чтение</span></h1>
  <span class="meta" id="stamp">загрузка…</span>
  <span class="grow"></span>
  <button id="pause" aria-pressed="true">● живые данные</button>
</header>
<nav id="nav"></nav>
<main>
  <div class="bar">
    <h2 id="title">—</h2>
    <span class="note" id="count"></span>
    <span class="grow"></span>
    <input type="search" id="q" placeholder="фильтр по строкам…" autocomplete="off">
  </div>
  <div class="tablewrap" id="wrap"><div class="empty">Подключение…</div></div>
</main>
<aside id="detail" data-open="false">
  <header>
    <h1 id="dtitle">Строка</h1>
    <span class="grow"></span>
    <button id="dclose">закрыть</button>
  </header>
  <div class="body" id="dbody"></div>
</aside>
<script>
const state = { data: null, key: null, q: "", selected: null, live: true };

const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = v => {
  if (v === null || v === undefined) return '<span class="null">NULL</span>';
  const s = String(v);
  if (s === "") return '<span class="null">пусто</span>';
  const t = s.length > 120 ? s.slice(0, 120) + "…" : s;
  return esc(t);
};
const maybeJSON = s => {
  if (typeof s !== "string") return null;
  const t = s.trim();
  if (!(t.startsWith("{") || t.startsWith("["))) return null;
  try { return JSON.parse(t); } catch { return null; }
};

function tableKey(db, table) { return db + "::" + table; }

function renderNav() {
  const nav = document.getElementById("nav");
  let html = "";
  for (const db of state.data.databases) {
    html += `<div class="dbname">${esc(db.name)} · ${esc(db.size)} · изменён ${esc(db.mtime)}</div>`;
    for (const t of db.tables) {
      const k = tableKey(db.name, t.name);
      const cur = k === state.key ? ' aria-current="true"' : '';
      html += `<button class="chip" data-key="${esc(k)}"${cur}><b>${esc(t.name)}</b><small>${t.total}</small></button>`;
    }
  }
  nav.innerHTML = html;
  nav.querySelectorAll(".chip").forEach(b => b.addEventListener("click", () => {
    state.key = b.dataset.key; state.selected = null; closeDetail(); render();
  }));
}

function current() {
  if (!state.data) return null;
  for (const db of state.data.databases)
    for (const t of db.tables) if (tableKey(db.name, t.name) === state.key) return { db, t };
  return null;
}

function matches(row, q) {
  if (!q) return true;
  return row.some(v => v !== null && String(v).toLowerCase().includes(q));
}

function render() {
  renderNav();
  const cur = current();
  const wrap = document.getElementById("wrap");
  if (!cur) { wrap.innerHTML = '<div class="empty">Нет данных</div>'; return; }
  const { db, t } = cur;
  document.getElementById("title").textContent = `${db.name}.${t.name}`;
  const q = state.q.trim().toLowerCase();
  const rows = t.rows.filter(r => matches(r, q));
  document.getElementById("count").textContent =
    `${rows.length} из ${t.rows.length} строк` +
    (t.truncated ? ` · показаны первые ${t.rows.length} из ${t.total}` : "") +
    ` · ${t.columns.length} полей`;

  let html = "<table><thead><tr>";
  for (const c of t.columns) html += `<th>${esc(c.name)}<em>${esc(c.type || "")}</em></th>`;
  html += "</tr></thead><tbody>";
  rows.forEach((row, i) => {
    const sel = state.selected === i ? ' aria-selected="true"' : "";
    html += `<tr data-i="${i}"${sel}>`;
    row.forEach((v, j) => {
      const num = typeof v === "number" ? ' class="num"' : "";
      const tip = v === null ? "NULL" : String(v).slice(0, 400);
      html += `<td${num} title="${esc(tip)}"><div class="cell">${fmt(v)}</div></td>`;
    });
    html += "</tr>";
  });
  html += "</tbody></table>";
  if (!rows.length) html = `<div class="empty">${t.rows.length ? "Ничего не найдено по фильтру" : "Таблица пуста"}</div>`;
  wrap.innerHTML = html;
  wrap.querySelectorAll("tbody tr").forEach(tr => tr.addEventListener("click", () => {
    const i = Number(tr.dataset.i);
    state.selected = i;
    showDetail(t, rows[i]);
    wrap.querySelectorAll("tbody tr").forEach(x => x.removeAttribute("aria-selected"));
    tr.setAttribute("aria-selected", "true");
  }));
}

function showDetail(t, row) {
  const d = document.getElementById("detail");
  document.getElementById("dtitle").textContent = t.name + " · запись";
  let html = "";
  t.columns.forEach((c, j) => {
    const v = row[j];
    const parsed = maybeJSON(v);
    let body;
    if (parsed !== null) body = `<pre>${esc(JSON.stringify(parsed, null, 2))}</pre>`;
    else if (v === null) body = '<span class="null">NULL</span>';
    else body = `<div class="v">${esc(String(v))}</div>`;
    html += `<div class="field"><div class="k">${esc(c.name)}${c.type ? " · " + esc(c.type) : ""}</div>${body}</div>`;
  });
  document.getElementById("dbody").innerHTML = html;
  d.dataset.open = "true";
}
function closeDetail() { document.getElementById("detail").dataset.open = "false"; }
document.getElementById("dclose").addEventListener("click", closeDetail);
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDetail(); });

async function load(first) {
  try {
    const r = await fetch("/api/data", { cache: "no-store" });
    const data = await r.json();
    state.data = data;
    document.getElementById("dot").classList.remove("off");
    document.getElementById("stamp").textContent = "обновлено " + data.now;
    if (!state.key) {
      const firstDb = data.databases.find(d => d.tables.length);
      state.key = firstDb ? tableKey(firstDb.name, firstDb.tables[0].name) : null;
    }
    if (!current()) {
      const firstDb = data.databases.find(d => d.tables.length);
      state.key = firstDb ? tableKey(firstDb.name, firstDb.tables[0].name) : null;
    }
    render();
    if (first) document.getElementById("stamp").classList.add("pulse");
  } catch (e) {
    document.getElementById("dot").classList.add("off");
    document.getElementById("stamp").textContent = "нет связи с сервером — он остановлен?";
  }
}

document.getElementById("q").addEventListener("input", e => {
  state.q = e.target.value; render();
});
document.getElementById("pause").addEventListener("click", e => {
  state.live = !state.live;
  e.currentTarget.setAttribute("aria-pressed", String(state.live));
  e.currentTarget.textContent = state.live ? "● живые данные" : "❚❚ на паузе";
  if (state.live) load();
});

load(true);
setInterval(() => { if (state.live) load(); }, 3000);
</script>
</body>
</html>
"""


def _clean(value):
    if isinstance(value, bytes):
        return f"<blob {len(value)} B>"
    if isinstance(value, float):
        return round(value, 6)
    return value


def list_tables(conn: sqlite3.Connection) -> list[dict]:
    names = [
        r[0]
        for r in conn.execute(
            "select name from sqlite_master where type in ('table','view')"
            " and name not like 'sqlite_%' order by name"
        )
    ]
    out = []
    for name in names:
        info = conn.execute(f'pragma table_info("{name}")').fetchall()
        columns = [{"name": r[1], "type": r[2]} for r in info]
        total = conn.execute(f'select count(*) from "{name}"').fetchone()[0]
        rows = [
            [_clean(r[i]) for i in range(len(columns))]
            for r in conn.execute(f'select * from "{name}" limit {MAX_ROWS}')
        ]
        out.append(
            {
                "name": name,
                "columns": columns,
                "total": total,
                "rows": rows,
                "truncated": total > len(rows),
            }
        )
    return out


def snapshot(paths: list[Path]) -> dict:
    dbs = []
    for path in paths:
        entry = {"name": path.name, "path": str(path), "tables": []}
        if not path.exists():
            entry.update(size="нет файла", mtime="—")
            dbs.append(entry)
            continue
        stat = path.stat()
        entry.update(
            size=f"{stat.st_size / 1024:.0f} KB",
            mtime=datetime.fromtimestamp(stat.st_mtime).strftime("%d.%m %H:%M:%S"),
        )
        try:
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                entry["tables"] = list_tables(conn)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            entry["tables"] = []
            entry["error"] = str(exc)
        dbs.append(entry)
    return {"now": datetime.now().strftime("%H:%M:%S"), "databases": dbs}


class Handler(BaseHTTPRequestHandler):
    dbs: list[Path] = DEFAULT_DBS

    def log_message(self, fmt, *args):  # тише в консоли
        pass

    def _send(self, body: bytes, ctype: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            self._send(PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif url.path == "/api/data":
            payload = snapshot(self.dbs)
            self._send(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )
        else:
            self._send(b'{"error":"not found"}', "application/json", 404)


def main() -> int:
    ap = argparse.ArgumentParser(description="Живая читалка SQLite-баз (только чтение)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--db", action="append", default=[], help="путь к .db (можно несколько)")
    args = ap.parse_args()

    Handler.dbs = [Path(p) for p in args.db] if args.db else DEFAULT_DBS
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Читалка баз: http://127.0.0.1:{args.port}/")
    for p in Handler.dbs:
        print(f"  {p}  {'ok' if p.exists() else 'НЕТ ФАЙЛА'}")
    print("Ctrl+C — остановить.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
