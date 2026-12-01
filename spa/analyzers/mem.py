"""Memory: /proc counters sampled into trace_marker, PSI, per-process RSS, reclaim events."""
from ..core import (Analyzer, Stat, TopN, register, tiles, tile, table, line, NS_PER_MS, NS_PER_S)

MEM_CHARTS = [
    ("可用内存", ["MemAvailable", "MemFree", "Cached"]),
    ("内存使用构成", ["AnonPages", "Shmem", "Slab", "Mapped", "PageTables", "KernelStack"]),
]
VM_CHARTS = [
    ("缺页频率", "次/秒", ["pgfault", "pgmajfault"]),
    ("内存回收", "页/秒", ["pgscan_kswapd", "pgscan_direct", "pgsteal_kswapd", "pgsteal_direct"]),
    ("换页 / 回写", "页/秒", ["pswpin", "pswpout", "pgpgin", "pgpgout"]),
]
VM_GAUGES = {"nr_dirty", "nr_writeback"}


class Proc:
    __slots__ = ("pid", "comm", "first", "last", "max", "max_at", "pts", "anon", "file")

    def __init__(self, pid, comm):
        self.pid = pid
        self.comm = comm
        self.first = None
        self.last = 0
        self.max = 0
        self.max_at = 0
        self.pts = []
        self.anon = 0
        self.file = 0


@register
class Mem(Analyzer):
    name = "mem"
    title = "内存"
    order = 40

    def __init__(self, ctx):
        super().__init__(ctx)
        self.mem = {}           # key -> [(t, kB)]
        self.vm = {}            # key -> [(t, cumulative)]
        self.psi = {}           # key -> [(t, value)]
        self.stat = []          # [(t, {cpuN: [user, nice, sys, idle, iowait, irq, softirq]})]
        self.procs = {}
        self.reclaim_open = {}  # pid -> ts
        self.reclaim = {}       # pid -> Stat
        self.top_reclaim = TopN(ctx.opts.top)
        self.kswapd_open = {}
        self.kswapd_ns = 0
        self.kswapd_n = 0
        self.compact_open = {}
        self.compact = Stat()
        self.oom = []

    def has_data(self):
        return bool(self.mem or self.procs or self.reclaim or self.oom or self.kswapd_n)

    # ---- markers ----

    def mark_mem(self, ev, f):
        t = self.ctx.rel(ev.ts)
        for k, v in f.items():
            self.mem.setdefault(k, []).append((t, int(v)))

    def mark_vm(self, ev, f):
        t = self.ctx.rel(ev.ts)
        for k, v in f.items():
            self.vm.setdefault(k, []).append((t, int(v)))

    def mark_psi(self, ev, f):
        t = self.ctx.rel(ev.ts)
        for k, v in f.items():
            self.psi.setdefault(k, []).append((t, float(v)))

    def mark_stat(self, ev, f):
        self.stat.append((self.ctx.rel(ev.ts), {k: [int(x) for x in v.split(",")]
                                                for k, v in f.items()}))

    def mark_rss(self, ev, f):
        pid = int(f["pid"])
        comm = f.get("comm", "")
        p = self.procs.get(pid)
        if p is None:
            p = self.procs[pid] = Proc(pid, comm)
        p.comm = comm           # exec keeps the pid
        rss = int(f["rss"])
        t = self.ctx.rel(ev.ts)
        if p.first is None:
            p.first = rss
        p.last = rss
        p.anon = int(f.get("anon", 0))
        p.file = int(f.get("file", 0))
        if rss >= p.max:
            p.max = rss
            p.max_at = t
        p.pts.append((t, rss))

    # ---- events ----

    def on_mm_vmscan_direct_reclaim_begin(self, ev):
        self.reclaim_open[ev.pid] = ev.ts

    def on_mm_vmscan_direct_reclaim_end(self, ev):
        s = self.reclaim_open.pop(ev.pid, None)
        if s is None:
            return
        d = ev.ts - s
        self.reclaim.setdefault(ev.pid, Stat()).add(d)
        self.top_reclaim.add(d, (self.ctx.rel(s), ev.pid, ev.comm, int(ev.f.get("nr_reclaimed", 0))))

    def on_mm_vmscan_kswapd_wake(self, ev):
        self.kswapd_open[int(ev.f.get("nid", 0))] = ev.ts
        self.kswapd_n += 1

    def on_mm_vmscan_kswapd_sleep(self, ev):
        s = self.kswapd_open.pop(int(ev.f.get("nid", 0)), None)
        if s is not None:
            self.kswapd_ns += ev.ts - s

    def on_mm_compaction_begin(self, ev):
        self.compact_open[ev.pid] = ev.ts

    def on_mm_compaction_end(self, ev):
        s = self.compact_open.pop(ev.pid, None)
        if s is not None:
            self.compact.add(ev.ts - s, self.ctx.rel(s))

    def on_mark_victim(self, ev):
        f = ev.f
        self.oom.append([self.ctx.rel(ev.ts), int(f.get("pid", 0)), f.get("comm", ""),
                         int(f.get("total_vm", 0)), int(f.get("anon_rss", 0))])

    def finish(self):
        for nid, s in self.kswapd_open.items():
            self.kswapd_ns += self.ctx.t1 - s

    # ---- report ----

    def _rates(self, key):
        pts = self.vm.get(key, [])
        if key in VM_GAUGES:
            return pts
        out = []
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            if t1 > t0:
                out.append((t1, (v1 - v0) / (t1 - t0)))
        return out

    def _delta(self, key):
        pts = self.vm.get(key)
        return pts[-1][1] - pts[0][1] if pts and len(pts) > 1 else 0

    def _psi_pct(self, key):
        """Stall % over the window from the cumulative *_total (us) counters."""
        pts = self.psi.get(key)
        if not pts or len(pts) < 2 or pts[-1][0] <= pts[0][0]:
            return None
        return (pts[-1][1] - pts[0][1]) / 1e6 / (pts[-1][0] - pts[0][0]) * 100

    def headline(self):
        out = []
        a = self.mem.get("MemAvailable")
        if a:
            out.append(tile("最低可用内存", min(v for _, v in a) / 1024, "f0", "MB"))
        p = self._psi_pct("mem_some_total")
        if p is not None:
            out.append(tile("内存压力 PSI some", p, "pct"))
        if self.reclaim:
            out.append(tile("直接回收", sum(s.n for s in self.reclaim.values()), "int", "次"))
        return out

    def result(self):
        ctx = self.ctx
        secs = ctx.window / NS_PER_S
        out = []
        t = []
        a = self.mem.get("MemAvailable")
        if a:
            tot = self.mem.get("MemTotal", [(0, 0)])[0][1]
            t += [tile("总内存", tot / 1024, "f0", "MB"),
                  tile("可用内存（最低）", min(v for _, v in a) / 1024, "f0", "MB"),
                  tile("可用内存变化", (a[-1][1] - a[0][1]) / 1024, "f1", "MB，结束 - 开始")]
        for name, key in (("major fault", "pgmajfault"), ("直接回收扫描", "pgscan_direct")):
            if key in self.vm:
                t.append(tile(name, self._delta(key), "int", "%.1f /s" % (self._delta(key) / secs)))
        for res in ("cpu", "mem", "io"):
            p = self._psi_pct("%s_some_total" % res)
            if p is not None:
                t.append(tile("PSI %s some" % res, p, "pct", "采集期间的 stall 时间占比"))
        if self.reclaim:
            t.append(tile("直接回收", sum(s.n for s in self.reclaim.values()), "int",
                          "最长 %.2f ms" % (max(s.max for s in self.reclaim.values()) / NS_PER_MS)))
        if self.kswapd_n:
            t.append(tile("kswapd 活跃", self.kswapd_ns / NS_PER_MS, "f1", "ms，唤醒 %d 次" % self.kswapd_n))
        if self.oom:
            t.append(tile("OOM kill", len(self.oom), "int"))
        if t:
            out.append(tiles(t))

        for title, keys in MEM_CHARTS:
            series = [(k, [(x, v / 1024) for x, v in self.mem[k]]) for k in keys if k in self.mem]
            if series:
                out.append(line(title, "MB", series, fmt="f1"))
        for title, unit, keys in VM_CHARTS:
            series = [(k, self._rates(k)) for k in keys if k in self.vm and self._delta(k)]
            if series:
                out.append(line(title, unit, series, fmt="f0"))
        psi = [(k.replace("_avg10", ""), self.psi[k]) for k in sorted(self.psi) if k.endswith("avg10")]
        if psi:
            out.append(line("PSI avg10", "%", psi, fmt="f2",
                            note="内核 10 秒滑动平均；更准确的窗口内数值见上面的 PSI 卡片"))

        if self.mem:
            out.append(table("/proc/meminfo", [
                ("k", "项", "str"), ("first", "开始 MB", "f1"), ("min", "最小 MB", "f1"),
                ("max", "最大 MB", "f1"), ("last", "结束 MB", "f1"), ("d", "变化 MB", "f1")],
                [[k, p[0][1] / 1024, min(v for _, v in p) / 1024, max(v for _, v in p) / 1024,
                  p[-1][1] / 1024, (p[-1][1] - p[0][1]) / 1024] for k, p in self.mem.items()],
                sort=None, limit=100))
        if self.vm:
            out.append(table("/proc/vmstat 增量", [
                ("k", "项", "str"), ("d", "增量", "int"), ("rate", "每秒", "f1")],
                [[k, self._delta(k), self._delta(k) / secs] for k in self.vm if k not in VM_GAUGES],
                sort="d", limit=100))
        if len(self.stat) > 1:
            out.append(self._stat_table())

        if self.procs:
            procs = list(self.procs.values())
            rows = [[p.pid, p.comm, p.first / 1024, p.max / 1024, p.last / 1024,
                     (p.last - p.first) / 1024, p.anon / 1024, p.file / 1024, p.max_at]
                    for p in procs]
            out.append(table("进程 RSS", [
                ("pid", "PID", "id"), ("comm", "名称", "str"), ("first", "开始 MB", "f1"),
                ("max", "最大 MB", "f1"), ("last", "结束 MB", "f1"), ("d", "变化 MB", "f1"),
                ("anon", "匿名 MB", "f1"), ("file", "文件 MB", "f1"), ("at", "最大值时刻 s", "f3")],
                rows, sort="max"))
            top = sorted(procs, key=lambda p: -p.max)[:6]
            out.append(line("RSS 最大的 6 个进程", "MB",
                            [("%s-%d" % (p.comm, p.pid), [(x, v / 1024) for x, v in p.pts]) for p in top]))
            grow = sorted(procs, key=lambda p: -(p.last - p.first))[:6]
            grow = [p for p in grow if p.last > p.first]
            if grow:
                out.append(line("RSS 增长最多的进程", "MB",
                                [("%s-%d" % (p.comm, p.pid), [(x, v / 1024) for x, v in p.pts])
                                 for p in grow]))
        if self.reclaim:
            out.append(table("直接回收（按线程）", [
                ("pid", "PID", "id"), ("comm", "名称", "str"), ("n", "次数", "int"),
                ("total", "总时间 ms", "f3"), ("max", "最长 ms", "f3")],
                [[pid, ctx.comm_of(pid), s.n, s.sum / NS_PER_MS, s.max / NS_PER_MS]
                 for pid, s in self.reclaim.items()], sort="total"))
            out.append(table("最长直接回收 Top %d" % ctx.opts.top, [
                ("t", "开始 s", "f6"), ("pid", "PID", "id"), ("comm", "名称", "str"),
                ("d", "时长 ms", "f3"), ("n", "回收页数", "int")],
                [[p[0], p[1], p[2], v / NS_PER_MS, p[3]] for v, p in self.top_reclaim.items()],
                sort="d"))
        if self.compact.n:
            out.append(tiles([tile("内存规整", self.compact.n, "int", "次"),
                              tile("规整最长", self.compact.max / NS_PER_MS, "f2", "ms")]))
        if self.oom:
            out.append(table("OOM victim", [
                ("t", "时间 s", "f6"), ("pid", "PID", "id"), ("comm", "名称", "str"),
                ("vm", "total_vm kB", "int"), ("rss", "anon_rss kB", "int")], self.oom))
        return out

    def _stat_table(self):
        (t0, a), (t1, b) = self.stat[0], self.stat[-1]
        rows = []
        for k in sorted(b, key=lambda s: (s != "cpu", int(s[3:] or -1))):
            if k not in a:
                continue
            d = [y - x for x, y in zip(a[k], b[k])]
            tot = sum(d) or 1
            rows.append([k, d[0] / tot * 100, d[2] / tot * 100, d[5] / tot * 100, d[6] / tot * 100,
                         d[4] / tot * 100, d[3] / tot * 100])
        return table("/proc/stat CPU 时间占比", [
            ("cpu", "CPU", "str"), ("user", "user", "pct"), ("sys", "system", "pct"),
            ("irq", "irq", "pct"), ("sirq", "softirq", "pct"), ("iow", "iowait", "pct"),
            ("idle", "idle", "pct")], rows, sort=None, limit=100,
            note="jiffies 粒度，和 sched 模块的利用率可以互相印证")
