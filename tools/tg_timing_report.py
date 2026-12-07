"""Telegram turn timing report (telegram-v2 G0.2). Read-only: parses `[tg timing]` lines, prints median and p95.

    python tools/tg_timing_report.py                          # server/javis.log
    python tools/tg_timing_report.py server/javis.log server/javis.log.before_restart.*.bak
    python tools/tg_timing_report.py --last 50 --markdown     # last 50 turns, as a Markdown table

Two line shapes share the `[tg timing]` prefix and are reported apart, so no turn counts twice:
  - the BOT line (`chat=...`), one per Telegram turn, written by telegram_bot._print_timing. Lines from before
    G0 have no `engine=` field and group under engine '-';
  - the CODEX line (`<sid> engine=codex ... first_output_ms=`), written inside the Codex branch of main.py.
Chat ids are not printed. Exit code is always 0.
"""
from __future__ import annotations

import argparse
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "[tg timing]"
BOT_METRICS = ("total_ms", "engine_ms", "first_event_ms", "queue_ms", "send_ms", "edit_ms", "reply_ms",
               "tg_delivery_s")
CODEX_METRICS = ("first_output_ms", "total_ms")
FIELD = re.compile(r"(\w+)=(\S+)")


def parse(paths):
    bot, codex = [], []
    for p in paths:
        try:
            text = Path(p).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            print(f"skip {p}: {e}", file=sys.stderr)
            continue
        for line in text.splitlines():
            i = line.find(PREFIX)
            if i < 0:
                continue
            rest = line[i + len(PREFIX):]
            f = dict(FIELD.findall(rest))
            if "chat" in f:
                bot.append(f)
            elif "first_output_ms" in f:
                codex.append(f)
    return bot, codex


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def p95(vals):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]


def summarize(rows, key, metrics):
    groups = {}
    for r in rows:
        groups.setdefault(key(r), []).append(r)
    out = []
    for g in sorted(groups, key=lambda k: (-len(groups[k]), str(k))):
        rs = groups[g]
        cells = {}
        for m in metrics:
            vals = [x for x in (_num(r.get(m)) for r in rs) if x is not None]
            cells[m] = (statistics.median(vals), p95(vals), len(vals)) if vals else None
        extra = {}
        fb = [r.get("fmt_fallback") for r in rs if r.get("fmt_fallback") in ("True", "False")]
        if fb:
            extra["fmt_fallback"] = f"{fb.count('True')}/{len(fb)}"
        fp = [r.get("fast_path") for r in rs if r.get("fast_path") in ("True", "False")]
        if fp:
            extra["fast_path"] = f"{fp.count('True')}/{len(fp)}"
        out.append((g, len(rs), cells, extra))
    return out


def _cell(c):
    if c is None:
        return "-"
    med, hi, _n = c
    return f"{int(med)} / {int(hi)}"


def render(title, summary, metrics, markdown):
    lines = [f"### {title}" if markdown else f"== {title} (median / p95)"]
    if not summary:
        lines.append("(no lines)")
        return "\n".join(lines)
    head = ["group", "n", *metrics, "fmt_fallback", "fast_path"]
    rows = [[str(g), str(n), *[_cell(cells[m]) for m in metrics], extra.get("fmt_fallback", "-"),
             extra.get("fast_path", "-")] for g, n, cells, extra in summary]
    if markdown:
        lines.append("Each cell: median / p95.\n")
        lines.append("| " + " | ".join(head) + " |")
        lines.append("|" + "---|" * len(head))
        lines += ["| " + " | ".join(r) + " |" for r in rows]
    else:
        w = [max(len(head[i]), *(len(r[i]) for r in rows)) for i in range(len(head))]
        lines.append("  ".join(h.ljust(w[i]) for i, h in enumerate(head)))
        lines += ["  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="*", help="log files (default: server/javis.log)")
    ap.add_argument("--last", type=int, default=0, help="only the last N lines of each shape")
    ap.add_argument("--markdown", action="store_true", help="print Markdown tables")
    a = ap.parse_args(argv)
    paths = a.paths or [str(ROOT / "server" / "javis.log")]
    bot, codex = parse(paths)
    if a.last > 0:
        bot, codex = bot[-a.last:], codex[-a.last:]
    print(f"files: {', '.join(Path(p).name for p in paths)} | bot lines: {len(bot)} | codex lines: {len(codex)}")
    print()
    print(render("Bot line by engine (all Telegram turns)",
                 summarize(bot, lambda r: r.get("engine", "-"), BOT_METRICS), BOT_METRICS, a.markdown))
    print()
    print(render("Codex branch by warm",
                 summarize(codex, lambda r: f"warm={r.get('warm', '-')}", CODEX_METRICS), CODEX_METRICS,
                 a.markdown))
    return 0


if __name__ == "__main__":
    sys.exit(main())
