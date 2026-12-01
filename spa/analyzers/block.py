"""Block IO request latency and throughput, workqueue execution time."""
import re
from array import array

from ..core import (Analyzer, Stat, TopN, register, tiles, tile, table, line, hist, lat_hist,
                    percentile, NS_PER_MS, NS_PER_S)


def op_of(rwbs):
    for c in rwbs:
        if c in "RWDF":
            return {"R": "read", "W": "write", "D": "discard", "F": "flush"}[c]
    return "other"


def devname(dev):
    d = int(dev)
    return "%d,%d" % (d >> 20, d & 0xfffff)


@register
class Block(Analyzer):
    name = "block"
    title = "块设备 IO"
    order = 50

    def __init__(self, ctx):
        super().__init__(ctx)
        self.inflight = {}      # (dev, sector) -> (ts, bytes, op, comm)
        self.stats = {}         # (dev, op) -> Stat of latency
        self.bytes = {}         # (dev, op) -> bytes
        self.lat = array("q")
        self.tput = {}          # op -> per-bucket bytes
        self.top = TopN(ctx.opts.top)
        self.errors = 0

    def has_data(self):
        return bool(self.stats)

    def on_block_rq_issue(self, ev):
        f = ev.f
        nbytes = int(f.get("bytes") or 0) or int(f.get("nr_sector", 0)) * 512
        self.inflight[(f["dev"], f["sector"])] = (ev.ts, nbytes, op_of(f.get("rwbs", "")),
                                                  f.get("comm", ev.comm))

    def on_block_rq_complete(self, ev):
        f = ev.f
        req = self.inflight.pop((f["dev"], f["sector"]), None)
        if req is None:
            return
        ts, nbytes, op, comm = req
        d = ev.ts - ts
        key = (devname(f["dev"]), op)
        self.stats.setdefault(key, Stat()).add(d)
        self.bytes[key] = self.bytes.get(key, 0) + nbytes
        self.lat.append(d)
        b = self.tput.get(op)
        if b is None:
            b = self.tput[op] = [0] * self.ctx.nbuckets
        b[self.ctx.bucket(ev.ts)] += nbytes
        self.top.add(d, (self.ctx.rel(ts), key[0], op, nbytes, comm))
        if int(f.get("error", 0)):
            self.errors += 1

    def _peak(self):
        """Highest per-bucket throughput summed over operations, MB/s."""
        n = self.ctx.nbuckets
        tot = [sum(b[i] for b in self.tput.values()) for i in range(n)]
        return max(tot, default=0) / (self.ctx.bucket_ns() / NS_PER_S) / 1048576

    def headline(self):
        lat = sorted(self.lat)
        return [tile("IO 延迟 p99", percentile(lat, 99) / 1000, "us", "%d 个请求" % len(lat))]

    def result(self):
        ctx = self.ctx
        secs = ctx.window / NS_PER_S
        lat = sorted(self.lat)
        out = [tiles([
            tile("IO 请求", len(lat), "int", "%.1f /s" % (len(lat) / secs)),
            tile("平均吞吐", sum(self.bytes.values()) / secs / 1048576, "f2",
                 "MB/s（整个窗口），峰值 %.0f MB/s" % self._peak()),
            tile("延迟 p50 / p99", "%.0f / %.0f us" % (percentile(lat, 50) / 1000,
                                                   percentile(lat, 99) / 1000), "str"),
            tile("最大延迟", (lat[-1] if lat else 0) / 1000, "us"),
            tile("错误", self.errors, "int"),
        ])]
        out.append(table("按设备 / 操作", [
            ("dev", "设备", "str"), ("op", "操作", "str"), ("n", "请求", "int"),
            ("mb", "数据 MB", "f2"), ("mbps", "MB/s", "f2"), ("avg", "平均延迟 us", "f1"),
            ("max", "最大延迟 us", "f1")],
            [[k[0], k[1], s.n, self.bytes[k] / 1048576, self.bytes[k] / secs / 1048576,
              s.avg / 1000, s.max / 1000] for k, s in self.stats.items()], sort="n"))
        bsec = ctx.bucket_ns() / NS_PER_S
        out.append(line("吞吐随时间变化", "MB/s", [
            (op, [(i * bsec, v / bsec / 1048576) for i, v in enumerate(b)])
            for op, b in self.tput.items()], fmt="f2"))
        out.append(hist("IO 延迟分布", "请求", lat_hist(lat)))
        out.append(table("最慢的请求 Top %d" % ctx.opts.top, [
            ("t", "发出 s", "f6"), ("dev", "设备", "str"), ("op", "操作", "str"),
            ("kb", "大小 KB", "f1"), ("d", "延迟 ms", "f3"), ("comm", "发起者", "str")],
            [[p[0], p[1], p[2], p[3] / 1024, v / NS_PER_MS, p[4]] for v, p in self.top.items()],
            sort="d"))
        return out


FUNC_RE = re.compile(r"^(\S+)")


@register
class Workqueue(Analyzer):
    name = "wq"
    title = "Workqueue"
    order = 60

    def __init__(self, ctx):
        super().__init__(ctx)
        self.open = {}          # (cpu, work) -> (ts, function)
        self.stats = {}         # function -> Stat
        self.top = TopN(ctx.opts.top)
        self.workers = {}       # function -> set(comm)

    def has_data(self):
        return bool(self.stats)

    @staticmethod
    def _func(f):
        m = FUNC_RE.match(f.get("function", "?"))   # "name (0xaddr)" with -R
        return m.group(1) if m else "?"

    def on_workqueue_execute_start(self, ev):
        self.open[(ev.cpu, ev.f["work"])] = (ev.ts, self._func(ev.f))

    def on_workqueue_execute_end(self, ev):
        s = self.open.pop((ev.cpu, ev.f["work"]), None)
        if s is None:
            return
        ts, fn = s
        d = ev.ts - ts
        self.stats.setdefault(fn, Stat()).add(d, self.ctx.rel(ts))
        self.workers.setdefault(fn, set()).add(ev.comm)
        self.top.add(d, (self.ctx.rel(ts), ev.cpu, fn, "%s-%d" % (ev.comm, ev.pid)))

    def result(self):
        secs = self.ctx.window / NS_PER_S
        st = self.stats
        out = [tiles([
            tile("work 执行", sum(s.n for s in st.values()), "int",
                 "%.0f /s" % (sum(s.n for s in st.values()) / secs)),
            tile("总执行时间", sum(s.sum for s in st.values()) / NS_PER_MS, "f2", "ms"),
            tile("最长单次", max(s.max for s in st.values()) / NS_PER_MS, "f3",
                 "ms，" + max(st, key=lambda k: st[k].max)),
        ])]
        out.append(table("按函数", [
            ("fn", "函数", "str"), ("n", "次数", "int"), ("total", "总时间 ms", "f3"),
            ("avg", "平均 us", "f1"), ("max", "最大 us", "f1"), ("at", "最大值时刻 s", "f6"),
            ("w", "worker", "str")],
            [[fn, s.n, s.sum / NS_PER_MS, s.avg / 1000, s.max / 1000, s.max_at,
              " ".join(sorted(self.workers[fn])[:3])] for fn, s in st.items()], sort="total"))
        out.append(table("最长的单次执行 Top %d" % self.ctx.opts.top, [
            ("t", "开始 s", "f6"), ("cpu", "CPU", "id"), ("fn", "函数", "str"),
            ("d", "时长 ms", "f3"), ("w", "worker", "str")],
            [[p[0], p[1], p[2], v / NS_PER_MS, p[3]] for v, p in self.top.items()], sort="d"))
        return out
