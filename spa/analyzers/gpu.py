"""msm GPU submits / frequency / power, and display (vblank, dpu commit and frame done)."""
from array import array

from ..core import (Analyzer, Stat, TopN, register, tiles, tile, table, line, hist, lat_hist,
                    percentile, step_points, NS_PER_MS, NS_PER_S)


@register
class Gpu(Analyzer):
    name = "gpu"
    title = "GPU"
    order = 70

    def __init__(self, ctx):
        super().__init__(ctx)
        self.submits = {}       # (ring, id) -> submit ts
        self.per_pid = {}       # pid -> [submits, gpu ns, Stat(submit -> retire)]
        self.busy_b = [0] * ctx.nbuckets
        self.busy = 0
        self.lat = array("q")
        self.top = TopN(ctx.opts.top)
        self.freq = []          # [(t, MHz)]
        self.gmu_freq = []
        self.power = []         # [(t, 'suspend'|'resume')]
        self.nsubmit = 0
        self.shrink = Stat()

    def has_data(self):
        return bool(self.nsubmit or self.freq or self.power or self.per_pid)

    def _pid(self, pid):
        p = self.per_pid.get(pid)
        if p is None:
            p = self.per_pid[pid] = [0, 0, Stat()]
        return p

    def on_msm_gpu_submit(self, ev):
        f = ev.f
        self.nsubmit += 1
        self.submits[(f["ringid"], f["id"])] = ev.ts
        self._pid(int(f["pid"]))[0] += 1

    def on_msm_gpu_submit_retired(self, ev):
        f = ev.f
        pid = int(f["pid"])
        elapsed = int(f["elapsed"])     # GPU execution time in ns
        p = self._pid(pid)
        p[1] += elapsed
        self.busy += elapsed
        self.ctx.add_span(self.busy_b, ev.ts - elapsed, ev.ts)
        s = self.submits.pop((f["ringid"], f["id"]), None)
        if s is not None:
            d = ev.ts - s
            p[2].add(d)
            self.lat.append(d)
            self.top.add(d, (self.ctx.rel(s), pid, self.ctx.comm_of(pid), int(f["ringid"]),
                             elapsed / 1000))

    def on_msm_gpu_freq_change(self, ev):
        self.freq.append((self.ctx.rel(ev.ts), int(ev.f["freq"]) / 1e6))

    def on_msm_gmu_freq_change(self, ev):
        self.gmu_freq.append((self.ctx.rel(ev.ts), int(ev.f["freq"]) / 1e6))

    def on_gpu_frequency(self, ev):
        self.freq.append((self.ctx.rel(ev.ts), int(ev.f["state"]) / 1000))

    def on_msm_gpu_suspend(self, ev):
        self.power.append((self.ctx.rel(ev.ts), "suspend"))

    def on_msm_gpu_resume(self, ev):
        self.power.append((self.ctx.rel(ev.ts), "resume"))

    def on_msm_gem_shrink(self, ev):
        self.shrink.add(int(ev.f.get("purged", 0)) + int(ev.f.get("evicted", 0)))

    def headline(self):
        if not self.nsubmit:
            return []
        return [tile("GPU 忙碌", self.busy / self.ctx.window * 100, "pct",
                     "%d submits" % self.nsubmit)]

    def result(self):
        ctx = self.ctx
        secs = ctx.window / NS_PER_S
        lat = sorted(self.lat)
        out = [tiles([
            tile("Submit", self.nsubmit, "int", "%.1f /s" % (self.nsubmit / secs)),
            tile("GPU 忙碌", self.busy / ctx.window * 100, "pct", "retired.elapsed 之和 / 窗口"),
            tile("submit→retire p50 / p99", "%.2f / %.2f ms" % (percentile(lat, 50) / NS_PER_MS,
                                                             percentile(lat, 99) / NS_PER_MS), "str"),
            tile("suspend / resume", "%d / %d" % (sum(1 for _, k in self.power if k == "suspend"),
                                                  sum(1 for _, k in self.power if k == "resume")),
                 "str"),
        ])]
        if self.nsubmit:
            bns = ctx.bucket_ns()
            bsec = bns / NS_PER_S
            out.append(line("GPU 忙碌随时间变化", "%",
                            [("busy", [(i * bsec, v / bns * 100) for i, v in enumerate(self.busy_b)])],
                            note="按 retire 时间向前推 elapsed 估算"))
        if self.freq:
            out.append(line("GPU 频率", "MHz", [("gpu", step_points(self.freq, ctx.rel(ctx.t1)))],
                            step=True, fmt="f0"))
        if self.gmu_freq:
            out.append(line("GMU 频率", "MHz", [("gmu", step_points(self.gmu_freq, ctx.rel(ctx.t1)))],
                            step=True, fmt="f0"))
        if self.per_pid:
            out.append(table("按进程", [
                ("pid", "PID", "id"), ("comm", "名称", "str"), ("n", "Submit", "int"),
                ("gpu", "GPU 时间 ms", "f2"), ("pct", "GPU%", "pct"), ("avg", "submit→retire 平均 ms", "f3"),
                ("max", "最大 ms", "f3")],
                [[pid, ctx.comm_of(pid), p[0], p[1] / NS_PER_MS, p[1] / ctx.window * 100,
                  p[2].avg / NS_PER_MS, p[2].max / NS_PER_MS] for pid, p in self.per_pid.items()],
                sort="gpu"))
        if lat:
            out.append(hist("submit→retire 延迟分布", "submits", lat_hist(lat)))
            out.append(table("最慢的 submit Top %d" % ctx.opts.top, [
                ("t", "submit s", "f6"), ("pid", "PID", "id"), ("comm", "名称", "str"),
                ("ring", "ring", "id"), ("d", "submit→retire ms", "f3"), ("gpu", "GPU 执行 us", "f1")],
                [[p[0], p[1], p[2], p[3], v / NS_PER_MS, p[4]] for v, p in self.top.items()], sort="d"))
        if self.power:
            out.append(table("GPU 电源事件", [("t", "时间 s", "f6"), ("k", "事件", "str")],
                             [list(x) for x in self.power], sort=None, desc=False))
        return out


@register
class Display(Analyzer):
    name = "display"
    title = "显示"
    order = 75

    def __init__(self, ctx):
        super().__init__(ctx)
        self.vbl = {}           # crtc -> [ts]
        self.commits = 0
        self.kick = {}          # drm_id -> kickoff ts
        self.kick_done = {}     # drm_id -> Stat(kickoff -> frame done)
        self.events = []        # timeouts / underruns
        self.clk = []           # [(t, MHz)]
        self.count = {}

    def has_data(self):
        return bool(self.vbl or self.count)

    def _n(self, name):
        self.count[name] = self.count.get(name, 0) + 1

    def on_drm_vblank_event(self, ev):
        self.vbl.setdefault(int(ev.f["crtc"]), []).append(ev.ts)

    def on_dpu_kms_commit(self, ev):
        self._n("dpu_kms_commit")

    def on_dpu_enc_kickoff(self, ev):
        self._n("dpu_enc_kickoff")
        self.kick[ev.f.get("drm_id")] = ev.ts

    def on_dpu_enc_frame_done_cb(self, ev):
        self._n("dpu_enc_frame_done_cb")
        s = self.kick.pop(ev.f.get("drm_id"), None)
        if s is not None:
            self.kick_done.setdefault(ev.f.get("drm_id"), Stat()).add(ev.ts - s, self.ctx.rel(s))

    def on_dpu_crtc_frame_event_done(self, ev):
        self._n("dpu_crtc_frame_event_done")

    def on_dpu_enc_frame_done_timeout(self, ev):
        self._n("dpu_enc_frame_done_timeout")
        self.events.append([self.ctx.rel(ev.ts), "frame_done_timeout", ev.rest])

    def on_dpu_enc_underrun_cb(self, ev):
        self._n("dpu_enc_underrun_cb")
        self.events.append([self.ctx.rel(ev.ts), "underrun", ev.rest])

    def on_dpu_core_perf_update_clk(self, ev):
        self.clk.append((self.ctx.rel(ev.ts), int(ev.f.get("clk_rate", 0)) / 1e6))

    def _intervals(self, ts):
        return [b - a for a, b in zip(ts, ts[1:])]

    def headline(self):
        out = []
        for crtc, ts in sorted(self.vbl.items())[:2]:
            iv = self._intervals(ts)
            if iv:
                med = sorted(iv)[len(iv) // 2]
                out.append(tile("crtc%d vblank" % crtc, NS_PER_S / med, "f1", "Hz"))
        if self.events:
            out.append(tile("underrun / timeout", len(self.events), "int"))
        return out

    def result(self):
        ctx = self.ctx
        out = []
        t = []
        rows = []
        series = []
        for crtc, ts in sorted(self.vbl.items()):
            iv = self._intervals(ts)
            if not iv:
                continue
            s = sorted(iv)
            med = s[len(s) // 2]
            late = sum(1 for v in iv if v > med * 1.5)
            t.append(tile("crtc%d 刷新率" % crtc, NS_PER_S / med, "f2", "Hz（中位间隔）"))
            rows.append([crtc, len(ts), NS_PER_S / med, med / NS_PER_MS, s[0] / NS_PER_MS,
                         s[-1] / NS_PER_MS, late])
            series.append(("crtc%d" % crtc, [(ctx.rel(b), (b - a) / NS_PER_MS)
                                             for a, b in zip(ts, ts[1:])]))
        for k in ("dpu_kms_commit", "dpu_enc_kickoff", "dpu_enc_frame_done_cb"):
            if k in self.count:
                t.append(tile(k, self.count[k], "int"))
        t.append(tile("underrun / frame_done_timeout", len(self.events), "int"))
        out.append(tiles(t))
        if rows:
            out.append(table("Vblank", [
                ("crtc", "CRTC", "id"), ("n", "次数", "int"), ("hz", "Hz", "f2"),
                ("med", "中位间隔 ms", "f3"), ("min", "最小 ms", "f3"), ("max", "最大 ms", "f3"),
                ("late", "间隔 > 1.5x 中位", "int")], rows))
            out.append(line("Vblank 间隔", "ms", series, fmt="f2",
                            note="平直 = 稳定刷新；尖峰 = 缺了 vblank（例如 crtc 被关或 IRQ 被延迟）"))
        if self.kick_done:
            out.append(table("kickoff → frame done", [
                ("id", "encoder drm_id", "str"), ("n", "帧", "int"), ("avg", "平均 ms", "f3"),
                ("max", "最大 ms", "f3"), ("at", "最大值时刻 s", "f6")],
                [[k, s.n, s.avg / NS_PER_MS, s.max / NS_PER_MS, s.max_at]
                 for k, s in self.kick_done.items()]))
        if self.clk:
            out.append(line("DPU core clock", "MHz", [("core", step_points(self.clk, ctx.rel(ctx.t1)))],
                            step=True, fmt="f0"))
        if self.events:
            out.append(table("Underrun / timeout", [
                ("t", "时间 s", "f6"), ("k", "事件", "str"), ("f", "字段", "str")], self.events,
                sort=None, desc=False))
        return out
