"""Plain-text rendering of the analysis result (terminal / report.txt)."""
import unicodedata


def fmt(v, f):
    if v is None or v == "":
        return ""
    if f == "str":
        return str(v)
    try:
        if f in ("int", "id"):
            return "%d" % v
        if f == "pct":
            return "%.2f%%" % v if abs(v) < 1 else "%.1f%%" % v
        if f in ("us", "ms", "s"):
            return "%.1f %s" % (v, f) if f != "s" else "%.3f s" % v
        if f.startswith("f"):
            return "%.*f" % (int(f[1:]), v)
    except (TypeError, ValueError):
        pass
    return str(v)


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s, w, right=False):
    gap = " " * max(w - width(s), 0)
    return gap + s if right else s + gap


def render_table(wd, rows_limit):
    cols = wd["cols"]
    rows = list(wd["rows"])
    if wd.get("sort"):
        k = [c["key"] for c in cols].index(wd["sort"])
        rows.sort(key=lambda r: (r[k] is None, r[k]), reverse=wd.get("desc", True))
    rows = rows[:rows_limit]
    cells = [[fmt(v, c["fmt"])[:60] for v, c in zip(r, cols)] for r in rows]
    heads = [c["label"] for c in cols]
    ws = [max([width(h)] + [width(r[i]) for r in cells]) for i, h in enumerate(heads)]
    num = [c["fmt"] != "str" for c in cols]
    out = ["  " + "  ".join(pad(h, w, n) for h, w, n in zip(heads, ws, num))]
    out.append("  " + "  ".join("-" * w for w in ws))
    for r in cells:
        out.append("  " + "  ".join(pad(v, w, n) for v, w, n in zip(r, ws, num)))
    return out


def render(res, rows_limit=15):
    out = ["sysperf report: %s" % res["trace"],
           "duration %.3f s, %d CPUs" % (res["duration"], res["ncpu"])]
    for k in ("uname", "modules", "command"):
        if res["meta"].get(k):
            out.append("%s: %s" % (k, res["meta"][k]))
    out.append("")
    out.append("== 概览")
    for t in res["headline"]:
        out.append("  %-24s %s  %s" % (t["label"], fmt(t["value"], t["fmt"]), t["note"] or ""))
    for m in res["modules"]:
        out.append("")
        out.append("== %s" % m["title"])
        for wd in m["widgets"]:
            typ = wd["type"]
            if typ == "tiles":
                for t in wd["items"]:
                    out.append("  %s: %s %s" % (t["label"], fmt(t["value"], t["fmt"]),
                                               "(%s)" % t["note"] if t["note"] else ""))
            elif typ == "table" and wd["rows"]:
                out.append("")
                out.append("-- %s (%d 行%s)" % (wd["title"], len(wd["rows"]),
                                               "，显示前 %d" % rows_limit
                                               if len(wd["rows"]) > rows_limit else ""))
                out += render_table(wd, rows_limit)
            elif typ == "bars":
                out.append("")
                out.append("-- %s" % wd["title"])
                vmax = wd.get("max") or max([i["value"] for i in wd["items"]] + [1e-9])
                for i in wd["items"]:
                    n = int(round(i["value"] / vmax * 40)) if vmax else 0
                    out.append("  %-14s %s %s" % (i["label"], ("#" * n).ljust(40),
                                                  fmt(i["value"], wd["fmt"])))
            elif typ == "hist":
                out.append("")
                out.append("-- %s" % wd["title"])
                cmax = max([b["count"] for b in wd["bins"]] + [1])
                for b in wd["bins"]:
                    out.append("  %-14s %s %d" % (b["label"], ("#" * int(round(b["count"] / cmax * 40)))
                                                  .ljust(40), b["count"]))
            elif typ == "text":
                out.append("-- %s" % wd["title"])
                out.append(wd["body"])
    return "\n".join(out) + "\n"
