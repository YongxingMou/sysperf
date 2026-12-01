"""Every event: counts, ring-buffer losses, user markers, and the events no analyzer handles
(kprobes, uprobes, extra -e events) with their hit rate and a field sample."""
from array import array

from ..core import (Analyzer, Stat, TopN, register, tiles, tile, table, line, hist, lat_hist,
                    percentile, rate_points, NS_PER_S, NS_PER_MS)

# exit probe suffixes paired with the entry probe of the same base name
RET_SUFFIX = ("_ret", "_return", "_exit", "_end")


@register
class Events(Analyzer):
    name = "events"
    title = "事件 / Probes"
    order = 90

    def __init__(self, ctx):
        super().__init__(ctx)
        self.count = {}
        self.first = {}
        self.last = {}
        self.sample = {}
        self.rate = {}          # unhandled event -> per-bucket count
        self.unhandled = set()
        self.user_markers = []
        self.open = {}          # (pid, base event) -> entry ts
        self.pairs = {}         # base event -> Stat of entry -> exit duration
        self.pair_vals = {}     # base event -> array of durations
        self.pair_top = {}      # base event -> TopN

    def any_event(self, ev, handled):
        n = ev.name
        if n not in self.count:
            self.count[n] = 0
            self.first[n] = ev.ts
            self.sample[n] = ev.rest[:300]
        self.count[n] += 1
        self.last[n] = ev.ts
        if not handled:
            self.unhandled.add(n)
            r = self.rate.get(n)
            if r is None:
                r = self.rate[n] = [0] * self.ctx.nbuckets
            r[self.ctx.bucket(ev.ts)] += 1
            self._pair(ev, n)

    def _pair(self, ev, n):
        for suf in RET_SUFFIX:
            if n.endswith(suf):
                base = n[:-len(suf)]
                s = self.open.pop((ev.pid, base), None)
                if s is not None:
                    d = ev.ts - s
                    if base not in self.pairs:
                        self.pairs[base] = Stat()
                        self.pair_vals[base] = array("q")
                        self.pair_top[base] = TopN(self.ctx.opts.top)
                    self.pairs[base].add(d)
                    self.pair_vals[base].append(d)
                    self.pair_top[base].add(d, (self.ctx.rel(s), ev.cpu, "%s-%d" % (ev.comm, ev.pid)))
                return
        self.open[(ev.pid, n)] = ev.ts

    def user_marker(self, ev, text):
        if len(self.user_markers) < 2000:
            self.user_markers.append([self.ctx.rel(ev.ts), ev.cpu, "%s-%d" % (ev.comm, ev.pid),
                                      text[:300]])

    def _lost(self):
        lost = {}
        for cpu, s in self.ctx.buffer_stats.items():
            n = s.get("overrun", 0) + s.get("dropped events", 0)
            if n:
                lost[cpu] = n
        return lost

    def headline(self):
        lost = self._lost()
        return [tile("事件总数", sum(self.count.values()), "int"),
                tile("丢失事件", sum(lost.values()), "int",
                     "ring buffer overrun，需加大 -b" if lost else "无")]

    def result(self):
        ctx = self.ctx
        secs = ctx.window / NS_PER_S
        lost = self._lost()
        out = [tiles([
            tile("事件总数", sum(self.count.values()), "int", "%d 种" % len(self.count)),
            tile("事件速率", sum(self.count.values()) / secs, "f0", "个/秒"),
            tile("丢失事件", sum(lost.values()), "int",
                 ("CPU " + ",".join(map(str, sorted(lost)))) if lost else "ring buffer 无溢出"),
            tile("其它事件 / probes", len(self.unhandled), "int", "没有专门模块分析的事件"),
        ])]
        if self.unhandled:
            un = sorted(self.unhandled, key=lambda n: -self.count[n])
            out.append(line("其它事件 / probes 触发频率（最多的 6 个）", "次/秒", [
                (n, rate_points(self.rate[n], ctx)) for n in un[:6]], fmt="f0"))
            out.append(table("其它事件 / probes", [
                ("ev", "事件", "str"), ("n", "次数", "int"), ("rate", "次/秒", "f1"),
                ("first", "首次 s", "f6"), ("last", "末次 s", "f6"), ("sample", "字段样例", "str")],
                [[n, self.count[n], self.count[n] / secs, ctx.rel(self.first[n]),
                  ctx.rel(self.last[n]), self.sample[n]] for n in un], sort="n"))
        for base, st in sorted(self.pairs.items(), key=lambda kv: -kv[1].sum):
            vals = sorted(self.pair_vals[base])
            out.append(tiles([
                tile(base + " 次数", st.n, "int", "入口 / 返回配对（同一线程）"),
                tile("平均耗时", st.avg / 1000, "us"),
                tile("p99", percentile(vals, 99) / 1000, "us"),
                tile("最大", st.max / 1000, "us"),
                tile("总耗时", st.sum / NS_PER_MS, "f2", "ms"),
            ]))
            out.append(hist("%s 耗时分布" % base, "次", lat_hist(vals),
                            note="%s 与 %s_ret 等返回事件在同一线程上配对" % (base, base)))
            out.append(table("%s 最慢 Top %d" % (base, ctx.opts.top), [
                ("t", "开始 s", "f6"), ("cpu", "CPU", "id"), ("who", "线程", "str"),
                ("d", "耗时 us", "f1")],
                [[p[0], p[1], p[2], v / 1000] for v, p in self.pair_top[base].items()], sort="d"))
        out.append(table("全部事件", [
            ("ev", "事件", "str"), ("n", "次数", "int"), ("rate", "次/秒", "f1"),
            ("h", "有专门分析", "str")],
            [[n, c, c / secs, "" if n in self.unhandled else "✓"] for n, c in self.count.items()],
            sort="n", limit=200))
        if self.user_markers:
            out.append(table("trace_marker（用户写入）", [
                ("t", "时间 s", "f6"), ("cpu", "CPU", "id"), ("who", "写入者", "str"),
                ("text", "内容", "str")], self.user_markers, sort=None, desc=False, limit=200,
                note="echo 'xxx' > /sys/kernel/tracing/trace_marker 可以在 trace 里打点"))
        if ctx.buffer_stats:
            out.append(table("Ring buffer 统计", [
                ("cpu", "CPU", "id"), ("ov", "overrun", "int"), ("cov", "commit overrun", "int"),
                ("drop", "dropped", "int")],
                [[c, s.get("overrun", 0), s.get("commit overrun", 0), s.get("dropped events", 0)]
                 for c, s in sorted(ctx.buffer_stats.items())], sort=None, limit=100))
        return out
