"""Analyzer framework: registry, dispatch, statistics and widget builders.

An analyzer is a class decorated with @register. It handles ftrace events with
methods named on_<event>(ev), sysperf markers with mark_<kind>(ev, fields) and,
optionally, every other trace_marker line with user_mark(ev, text),
then returns its report from result() as a list of widgets (see the widget
builders at the end of this file). The web UI and the text report render the
widgets generically, so a new analyzer needs no UI code.
"""
import heapq
import math
from array import array

from .reader import parse_fields

REGISTRY = []


def register(cls):
    REGISTRY.append(cls)
    return cls


NS_PER_MS = 1000000
NS_PER_S = 1000000000


class Context:
    def __init__(self, t0, t1, opts, meta=None, buffer_stats=None):
        self.t0 = t0
        self.t1 = t1
        self.opts = opts
        self.meta = meta or {}
        self.buffer_stats = buffer_stats or {}
        self.cpus = set()
        self.comm = {}          # pid -> latest comm
        self.cpu_info = {}      # cpu -> {cur,min,max,policy,cluster,capacity}
        self.idle_names = {}    # cpu -> [state names]
        self.overlays = []      # extra timeline rows filled by analyzers in finish()
        self.raw = RawEvents(t0, opts.max_events) if opts.max_events else None
        self.user_marks = []    # [us since t0, text] of user trace_marker lines (timeline flags)
        self.event_system = {}  # event name -> trace system (sched, irq, kprobes, ...)
        self.nbuckets = opts.buckets

    @property
    def window(self):
        return max(self.t1 - self.t0, 1)

    def rel(self, ts):
        """Seconds since trace start."""
        return (ts - self.t0) / NS_PER_S

    def bucket(self, ts):
        b = (ts - self.t0) * self.nbuckets // self.window
        return min(max(b, 0), self.nbuckets - 1)

    def add_span(self, arr, start, end, weight=1.0):
        """Spread the duration [start, end) over the time buckets of arr (ns per bucket)."""
        if end <= start:
            return
        w = self.window
        n = self.nbuckets
        b = self.bucket(start)
        while start < end and b < n:
            bend = self.t0 + (b + 1) * w // n
            seg = min(end, bend) - start
            if seg > 0:
                arr[b] += seg * weight
            start = bend
            b += 1

    def bucket_ns(self):
        return self.window / self.nbuckets

    def comm_of(self, pid):
        return self.comm.get(pid, "<%d>" % pid)

    def cpu_label(self, cpu):
        info = self.cpu_info.get(cpu)
        if info and "policy" in info:
            return "cpu%d (p%s)" % (cpu, info["policy"])
        return "cpu%d" % cpu


class RawEvents:
    """The raw events of the capture for the event list under the CPU timeline, column-wise
    (ts in ns since the trace start, interned event and comm names), capped at `cap`."""

    def __init__(self, t0, cap):
        self.t0 = t0
        self.cap = cap
        self.ts = array("q")
        self.cpu = array("h")
        self.pid = array("i")
        self.name = array("H")
        self.comm = array("I")
        self.text = []
        self.names = {}
        self.comms = {}
        self.dropped = 0

    @staticmethod
    def _intern(d, k):
        i = d.get(k)
        if i is None:
            i = d[k] = len(d)
        return i

    def add(self, ev, text=None):
        if len(self.text) >= self.cap:
            self.dropped += 1
            return
        self.ts.append(ev.ts - self.t0)
        self.cpu.append(ev.cpu)
        self.pid.append(ev.pid)
        self.name.append(self._intern(self.names, ev.name))
        self.comm.append(self._intern(self.comms, ev.comm))
        self.text.append(ev.rest if text is None else text)

    def export(self, systems=None):
        """systems: {event name: trace system} to group the event types in the UI."""
        systems = systems or {}
        names = list(self.names)
        return {"ts": list(self.ts), "cpu": list(self.cpu), "pid": list(self.pid),
                "name": list(self.name), "comm": list(self.comm), "text": self.text,
                "names": names, "systems": [systems.get(n, "other") for n in names],
                "comms": list(self.comms), "dropped": self.dropped}


class Analyzer:
    name = "base"
    title = "base"
    order = 100

    def __init__(self, ctx):
        self.ctx = ctx

    def handlers(self):
        h = {}
        for attr in dir(self):
            if attr.startswith("on_"):
                h[attr[3:]] = getattr(self, attr)
        return h

    def marker_handlers(self):
        h = {}
        for attr in dir(self):
            if attr.startswith("mark_"):
                h[attr[5:]] = getattr(self, attr)
        return h

    def finish(self):
        pass

    def has_data(self):
        return True

    def headline(self):
        """Tiles shown on the overview page."""
        return []

    def result(self):
        return []


class Stat:
    """count / sum / max (with where the max happened)."""
    __slots__ = ("n", "sum", "max", "max_at", "min")

    def __init__(self):
        self.n = 0
        self.sum = 0
        self.max = 0
        self.max_at = None
        self.min = None

    def add(self, v, at=None):
        self.n += 1
        self.sum += v
        if v > self.max or self.n == 1:
            self.max = v
            self.max_at = at
        if self.min is None or v < self.min:
            self.min = v

    @property
    def avg(self):
        return self.sum / self.n if self.n else 0


class TopN:
    """Keep the n largest (value, payload) items."""

    def __init__(self, n):
        self.n = n
        self.h = []
        self.seq = 0

    def add(self, value, payload):
        self.seq += 1
        item = (value, self.seq, payload)
        if len(self.h) < self.n:
            heapq.heappush(self.h, item)
        elif value > self.h[0][0]:
            heapq.heapreplace(self.h, item)

    def items(self):
        return [(v, p) for v, _, p in sorted(self.h, reverse=True)]


def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0
    k = (len(sorted_vals) - 1) * p / 100.0
    lo = int(math.floor(k))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


# latency histogram edges in microseconds
LAT_EDGES_US = [0, 10, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]


def lat_hist(vals_ns, edges_us=LAT_EDGES_US):
    counts = [0] * len(edges_us)
    for v in vals_ns:
        us = v / 1000
        i = len(edges_us) - 1
        while i > 0 and us < edges_us[i]:
            i -= 1
        counts[i] += 1
    bins = []
    for i, lo in enumerate(edges_us):
        hi = edges_us[i + 1] if i + 1 < len(edges_us) else None
        bins.append({"label": fmt_us_range(lo, hi), "count": counts[i]})
    return bins


def fmt_us_range(lo, hi):
    def f(us):
        return "%gms" % (us / 1000) if us >= 1000 else "%gus" % us
    return "≥" + f(lo) if hi is None else "%s–%s" % (f(lo), f(hi))


def lttb(points, n):
    """Largest-Triangle-Three-Buckets downsampling of [(x, y), ...]."""
    if len(points) <= n or n < 3:
        return points
    out = [points[0]]
    every = (len(points) - 2) / (n - 2)
    a = 0
    for i in range(n - 2):
        s = int(math.floor((i + 1) * every)) + 1
        e = min(int(math.floor((i + 2) * every)) + 1, len(points))
        avg_x = sum(p[0] for p in points[s:e]) / max(e - s, 1)
        avg_y = sum(p[1] for p in points[s:e]) / max(e - s, 1)
        rs = int(math.floor(i * every)) + 1
        re_ = int(math.floor((i + 1) * every)) + 1
        ax, ay = points[a]
        best, best_i = -1, rs
        for j in range(rs, re_):
            area = abs((ax - avg_x) * (points[j][1] - ay) - (ax - points[j][0]) * (avg_y - ay))
            if area > best:
                best, best_i = area, j
        out.append(points[best_i])
        a = best_i
    out.append(points[-1])
    return out


def rate_points(counts, ctx, min_bucket_s=0.1):
    """Per-bucket event counts -> [(t_s, events/s)], merging buckets so each covers at least
    min_bucket_s (short buckets alias periodic events, e.g. 60 Hz into 1 or 2 per bucket)."""
    bsec = ctx.bucket_ns() / NS_PER_S
    k = max(1, int(math.ceil(min_bucket_s / bsec)))
    out = []
    for i in range(0, len(counts), k):
        n = len(counts[i:i + k])
        out.append((i * bsec, sum(counts[i:i + k]) / (n * bsec)))
    return out


def step_points(changes, t_end):
    """[(t, v), ...] value changes -> points drawable as a step line ending at t_end."""
    pts = list(changes)
    if pts and pts[-1][0] < t_end:
        pts.append((t_end, pts[-1][1]))
    return pts


# ---- widget builders -------------------------------------------------------
# Column formats understood by the renderers:
#   id (plain integer) int f0..f6 pct ms us s str


def tiles(items):
    """items: [(label, value, fmt, note)]"""
    return {"type": "tiles", "items": [
        {"label": l, "value": v, "fmt": f, "note": n} for l, v, f, n in items]}


def tile(label, value, fmt="str", note=""):
    return (label, value, fmt, note)


def table(title, cols, rows, sort=None, desc=True, note="", limit=50, wid=None):
    """cols: [(key, label, fmt)], rows: list of lists aligned with cols."""
    return {"type": "table", "title": title, "id": wid,
            "cols": [{"key": k, "label": l, "fmt": f} for k, l, f in cols],
            "rows": rows, "sort": sort, "desc": desc, "note": note, "limit": limit}


def line(title, unit, series, step=False, note="", fmt="f1", max_points=1500):
    """series: [(name, [(t_s, v), ...])]"""
    out = []
    for name, pts in series:
        if not step:
            pts = lttb(pts, max_points)
        elif len(pts) > max_points * 2:
            stride = len(pts) / (max_points * 2)
            pts = [pts[int(i * stride)] for i in range(max_points * 2)] + [pts[-1]]
        out.append({"name": name, "points": [[round(t, 6), v] for t, v in pts]})
    return {"type": "line", "title": title, "unit": unit, "series": out, "step": step,
            "note": note, "fmt": fmt}


def bars(title, unit, items, fmt="f1", note="", max_value=None):
    """items: [(label, value, detail)]"""
    return {"type": "bars", "title": title, "unit": unit, "fmt": fmt, "note": note,
            "max": max_value,
            "items": [{"label": l, "value": v, "detail": d} for l, v, d in items]}


def hist(title, unit, bins, note=""):
    return {"type": "hist", "title": title, "unit": unit, "bins": bins, "note": note}


def stack(title, unit, categories, series, note="", fmt="pct"):
    """100% stacked horizontal bars. series: [(name, [value per category])]"""
    return {"type": "stack", "title": title, "unit": unit, "fmt": fmt, "note": note,
            "categories": categories,
            "series": [{"name": n, "values": v} for n, v in series]}


def heatmap(title, unit, ylabels, values, x0, dx, note="", fmt="pct", vmax=None):
    """values[y][x]; x axis is time: x0 + i * dx seconds."""
    return {"type": "heatmap", "title": title, "unit": unit, "ylabels": ylabels,
            "values": values, "x0": x0, "dx": dx, "note": note, "fmt": fmt, "vmax": vmax}


def text(title, body):
    return {"type": "text", "title": title, "body": body}


__all__ = ["register", "REGISTRY", "Context", "RawEvents", "Analyzer", "Stat", "TopN", "percentile",
           "lat_hist", "lttb", "step_points", "rate_points", "tiles", "tile", "table", "line", "bars",
           "hist", "stack", "heatmap", "text", "parse_fields", "NS_PER_MS", "NS_PER_S"]
