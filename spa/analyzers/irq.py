"""Hard IRQ and softirq handler time."""
from array import array

from ..core import (Analyzer, Stat, TopN, register, tiles, tile, table, bars, line, rate_points,
                    NS_PER_MS, NS_PER_S)

SOFTIRQ = ["HI", "TIMER", "NET_TX", "NET_RX", "BLOCK", "IRQ_POLL", "TASKLET", "SCHED",
           "HRTIMER", "RCU"]


@register
class Irq(Analyzer):
    name = "irq"
    title = "中断"
    order = 20

    def __init__(self, ctx):
        super().__init__(ctx)
        self.open = {}          # (cpu, kind, id) -> entry ts
        self.stats = {}         # (kind, id) -> Stat
        self.names = {}         # irq number -> name
        self.cpu_ns = {}        # (cpu, kind) -> ns
        self.rate = {}          # (kind, id) -> per-bucket count
        self.top = TopN(ctx.opts.top)
        self.overlay = {}       # cpu -> flat [start_us, dur_us, label_idx]
        self.labels = []
        self.label_idx = {}
        self.noverlay = 0

    def has_data(self):
        return bool(self.stats)

    def _label(self, key):
        i = self.label_idx.get(key)
        if i is None:
            i = self.label_idx[key] = len(self.labels)
            self.labels.append(self._name(key))
        return i

    def _name(self, key):
        kind, i = key
        if kind == "irq":
            return "irq %d %s" % (i, self.names.get(i, ""))
        return "softirq %s" % (SOFTIRQ[i] if 0 <= i < len(SOFTIRQ) else i)

    def _enter(self, ev, kind, i):
        self.open[(ev.cpu, kind, i)] = ev.ts

    def _exit(self, ev, kind, i):
        start = self.open.pop((ev.cpu, kind, i), None)
        if start is None:
            return
        d = ev.ts - start
        key = (kind, i)
        st = self.stats.get(key)
        if st is None:
            st = self.stats[key] = Stat()
            self.rate[key] = [0] * self.ctx.nbuckets
        st.add(d, self.ctx.rel(start))
        self.rate[key][self.ctx.bucket(start)] += 1
        ck = (ev.cpu, kind)
        self.cpu_ns[ck] = self.cpu_ns.get(ck, 0) + d
        self.top.add(d, (self.ctx.rel(start), ev.cpu, self._name(key)))
        if self.noverlay < self.ctx.opts.max_slices // 4:
            s = self.overlay.get(ev.cpu)
            if s is None:
                s = self.overlay[ev.cpu] = array("q")
            su = (start - self.ctx.t0) // 1000
            s.extend((su, max(d // 1000, 1), self._label(key)))
            self.noverlay += 1

    def on_irq_handler_entry(self, ev):
        i = int(ev.f["irq"])
        self.names[i] = ev.f.get("name", "")
        self._enter(ev, "irq", i)

    def on_irq_handler_exit(self, ev):
        self._exit(ev, "irq", int(ev.f["irq"]))

    def on_softirq_entry(self, ev):
        self._enter(ev, "softirq", int(ev.f["vec"]))

    def on_softirq_exit(self, ev):
        self._exit(ev, "softirq", int(ev.f["vec"]))

    def finish(self):
        if self.overlay:
            self.ctx.overlays.append({
                "name": "irq/softirq", "labels": self.labels, "events": "^(irq_handler|softirq)_",
                "lanes": {str(c): list(s) for c, s in self.overlay.items()}})

    def headline(self):
        secs = self.ctx.window / NS_PER_S
        n = sum(s.n for k, s in self.stats.items() if k[0] == "irq")
        worst = max(self.stats.items(), key=lambda kv: kv[1].max, default=None)
        return [tile("硬中断", n / secs, "f0", "次/秒"),
                tile("最长中断处理", worst[1].max / 1000 if worst else 0, "us",
                     self._name(worst[0]) if worst else "")]

    def result(self):
        ctx = self.ctx
        win = ctx.window
        secs = win / NS_PER_S
        hard = [(k, s) for k, s in self.stats.items() if k[0] == "irq"]
        soft = [(k, s) for k, s in self.stats.items() if k[0] == "softirq"]
        hard_ns = sum(s.sum for _, s in hard)
        soft_ns = sum(s.sum for _, s in soft)
        ncpu = max(len(ctx.cpus), 1)
        out = [tiles([
            tile("硬中断", sum(s.n for _, s in hard) / secs, "f0", "次/秒"),
            tile("软中断", sum(s.n for _, s in soft) / secs, "f0", "次/秒"),
            tile("硬中断占 CPU", hard_ns / (win * ncpu) * 100, "pct", "所有 CPU 平均"),
            tile("软中断占 CPU", soft_ns / (win * ncpu) * 100, "pct", "所有 CPU 平均"),
        ])]
        cols = [("name", "中断", "str"), ("n", "次数", "int"), ("rate", "次/秒", "f1"),
                ("total", "总时间 ms", "f3"), ("avg", "平均 us", "f2"), ("max", "最大 us", "f2"),
                ("at", "最大值时刻 s", "f6")]
        out.append(table("硬中断", cols, [
            [self._name(k), s.n, s.n / secs, s.sum / NS_PER_MS, s.avg / 1000, s.max / 1000, s.max_at]
            for k, s in hard], sort="total"))
        out.append(table("软中断", cols, [
            [self._name(k), s.n, s.n / secs, s.sum / NS_PER_MS, s.avg / 1000, s.max / 1000, s.max_at]
            for k, s in soft], sort="total"))
        cpus = sorted({c for c, _ in self.cpu_ns})
        out.append(bars("各 CPU 中断时间占比（硬 + 软）", "%", [
            (ctx.cpu_label(c),
             round((self.cpu_ns.get((c, "irq"), 0) + self.cpu_ns.get((c, "softirq"), 0)) / win * 100, 3),
             "hard %.2f ms, soft %.2f ms" % (self.cpu_ns.get((c, "irq"), 0) / NS_PER_MS,
                                             self.cpu_ns.get((c, "softirq"), 0) / NS_PER_MS))
            for c in cpus], fmt="f2"))
        busiest = sorted(self.stats.items(), key=lambda kv: -kv[1].n)[:5]
        out.append(line("中断频率（次数最多的 5 个）", "次/秒", [
            (self._name(k), rate_points(self.rate[k], ctx)) for k, _ in busiest], fmt="f0"))
        out.append(table("最长的单次处理 Top %d" % ctx.opts.top, [
            ("t", "时间 s", "f6"), ("cpu", "CPU", "id"), ("name", "中断", "str"),
            ("d", "时长 us", "f2")],
            [[p[0], p[1], p[2], v / 1000] for v, p in self.top.items()], sort="d"))
        return out
