"""KMS commit path of the msm/DPU driver, per test step.

Needs the "kms" record module (tracepoints of drm_msm_atomic / dpu / drm vblank / rpm and
the kms_* kprobes). A workload marks its steps in trace_marker with
    "<TAG>_STEP <name> begin" ... "<TAG>_STEP <name> end"
(e.g. KMS_STEP, MT_STEP); every event is attributed to the open step. Without markers
the whole capture is one step.

Per step it reports which ioctls came in and how long they took, how many atomic commits
ran, in which thread and how long the commit tail took, whether a modeset / power
transition happened (encoder, crtc, panel, bridge, runtime PM), which SSPP each plane
got with its source/destination size and format, and the CTL_FLUSH masks (decoded).
"""
import re
from array import array

from ..core import (Analyzer, Stat, register, tiles, tile, table, line, NS_PER_MS, NS_PER_S)

STEP_RE = re.compile(r"^(\w*STEP)\s+(\S+)\s+(begin|end|fail)\b")

# kprobes created by sysperf-record.sh -m kms (entry kms_<f>, return kms_<f>_ret)
IOCTLS = {
    "drm_mode_atomic_ioctl": "ATOMIC", "drm_mode_setcrtc": "SETCRTC", "drm_mode_setplane": "SETPLANE",
    "drm_mode_page_flip_ioctl": "PAGE_FLIP", "drm_mode_cursor_ioctl": "CURSOR",
    "drm_mode_obj_set_property_ioctl": "SETPROPERTY", "drm_mode_rmfb_ioctl": "RMFB",
    "drm_mode_getconnector": "GETCONNECTOR", "drm_release": "close",
}
POWER = ["drm_panel_prepare", "drm_panel_enable", "drm_panel_disable", "drm_panel_unprepare",
         "msm_edp_bridge_atomic_enable", "msm_edp_bridge_atomic_disable",
         "msm_dp_ctrl_on_link", "msm_dp_ctrl_on_stream",
         "dpu_runtime_suspend", "dpu_runtime_resume", "mdss_runtime_suspend", "mdss_runtime_resume"]
PROBES = list(IOCTLS) + POWER

# enum dpu_sspp
SSPP = ["NONE", "VIG0", "VIG1", "VIG2", "VIG3", "RGB0", "RGB1", "RGB2", "RGB3",
        "DMA0", "DMA1", "DMA2", "DMA3", "DMA4", "DMA5", "CURSOR0", "CURSOR1"]

# CTL_FLUSH bits of the active-CTL (DPU >= 5) layout, dpu_hw_ctl.c
FLUSH_BITS = {0: "VIG0", 1: "VIG1", 2: "VIG2", 18: "VIG3", 3: "RGB0", 4: "RGB1", 5: "RGB2", 19: "RGB3",
              11: "DMA0", 12: "DMA1", 24: "DMA2", 25: "DMA3", 13: "DMA4", 14: "DMA5",
              6: "LM0", 7: "LM1", 8: "LM2", 9: "LM3", 10: "LM4", 20: "LM5", 21: "LM6", 27: "LM7",
              16: "WB", 17: "CTL", 22: "DSC", 23: "MERGE_3D", 26: "CDM", 28: "CWB", 29: "DSPP",
              30: "PERIPH", 31: "INTF"}


def sspp_name(i):
    i = int(i)
    return SSPP[i] if 0 <= i < len(SSPP) else str(i)


def flush_decode(v):
    names = [FLUSH_BITS.get(b, "bit%d" % b) for b in range(32) if v >> b & 1]
    return "+".join(names)


def fourcc(v):
    v = int(v)
    s = "".join(chr((v >> (8 * i)) & 0xff) for i in range(4))
    return s if s.isprintable() else hex(v)


def _num(s):
    return int(s, 0) if isinstance(s, str) else int(s)


class Step:
    def __init__(self, name, tag, t0):
        self.name = name
        self.tag = tag
        self.t0 = t0
        self.t1 = None
        self.ioctl = {}         # kind -> Stat (ns)
        self.ioctl_err = {}     # kind -> {ret: n}
        self.tail = Stat()
        self.tail_thread = {}   # "comm" -> n
        self.tail_async = {0: 0, 1: 0}
        self.wait = Stat()
        self.async_flush = Stat()   # msm_atomic_async_commit (vsync - 1 ms timer): one flush per frame
        self.async_thread = {}
        self.flush = {}         # pending_flush_ret -> n
        self.planes = {}        # (plane, sspp, stage, fmt) -> n
        self.rects = {}         # (sspp, rect, src, dst) -> n
        self.power = {}         # probe -> Stat
        self.modeset = {}       # tracepoint -> n
        self.rpm = {}           # (device, "resume"/"suspend") -> n
        self.mixers = set()     # LM indexes used (dpu_crtc_setup_lm_bounds)
        self.vblank = 0
        self.flip_events = 0
        self.frame_done = 0
        self.clk = set()


@register
class Kms(Analyzer):
    name = "kms"
    title = "KMS 提交（按步骤）"
    order = 76

    def __init__(self, ctx):
        super().__init__(ctx)
        self.steps = []
        self.cur = None
        self.outside = Step("(步骤之外)", "", ctx.t0)
        self.open = {}          # (pid, probe) -> [entry ts]
        self.tail_open = {}     # pid -> (ts, async, step)
        self.wait_open = {}
        self.async_open = {}
        self.seq = []           # modeset / power sequence rows
        self.tail_pts = []      # (t_s, ms, step)
        self.overlay = {}       # cpu -> flat [start_us, dur_us, label_idx]
        self.labels = []
        self.label_idx = {}
        self.seen = 0

    # ---- dispatch of the dynamically named kprobe events
    def handlers(self):
        h = super().handlers()
        for f in PROBES:
            h["kms_" + f] = lambda ev, f=f: self._probe_in(ev, f)
            h["kms_" + f + "_ret"] = lambda ev, f=f: self._probe_out(ev, f)
        return h

    def has_data(self):
        return self.seen > 0

    def _st(self):
        return self.cur or self.outside

    def _hit(self):
        self.seen += 1

    # ---- steps
    def user_mark(self, ev, text):
        m = STEP_RE.match(text)
        if not m:
            return
        tag, name, what = m.groups()
        if what == "begin":
            if self.cur:
                self.cur.t1 = ev.ts
            self.cur = Step(name, tag, ev.ts)
            self.steps.append(self.cur)
        elif self.cur and self.cur.name == name:
            self.cur.t1 = ev.ts
            self.cur = None

    # ---- kprobes: ioctls and power
    def _probe_in(self, ev, f):
        self._hit()
        self.open.setdefault((ev.pid, f), []).append((ev.ts, self._st()))

    def _probe_out(self, ev, f):
        stk = self.open.get((ev.pid, f))
        if not stk:
            return
        t, st = stk.pop()
        d = ev.ts - t
        ret = ev.f.get("ret")
        if f in IOCTLS:
            k = IOCTLS[f]
            st.ioctl.setdefault(k, Stat()).add(d, self.ctx.rel(t))
            if ret is not None and int(ret) < 0:
                e = st.ioctl_err.setdefault(k, {})
                e[int(ret)] = e.get(int(ret), 0) + 1
        else:
            st.power.setdefault(f, Stat()).add(d, self.ctx.rel(t))
            self.seq.append([self.ctx.rel(t), st.name, f, d / NS_PER_MS, "%s-%d" % (ev.comm, ev.pid)])

    # ---- commit tail
    def on_msm_atomic_commit_tail_start(self, ev):
        self._hit()
        self.tail_open[ev.pid] = (ev.ts, int(ev.f.get("async", 0)), self._st())

    def on_msm_atomic_commit_tail_finish(self, ev):
        o = self.tail_open.pop(ev.pid, None)
        if not o:
            return
        t, asy, st = o
        d = ev.ts - t
        st.tail.add(d, self.ctx.rel(t))
        who = re.sub(r"[:/].*$", "", ev.comm)  # kworker/u49:2 -> kworker
        st.tail_thread[who] = st.tail_thread.get(who, 0) + 1
        st.tail_async[asy] = st.tail_async.get(asy, 0) + 1
        self.tail_pts.append((self.ctx.rel(t), d / NS_PER_MS))
        if len(self.tail_pts) < self.ctx.opts.max_slices:
            lab = "commit %s" % st.name
            i = self.label_idx.get(lab)
            if i is None:
                i = self.label_idx[lab] = len(self.labels)
                self.labels.append(lab)
            s = self.overlay.get(ev.cpu)
            if s is None:
                s = self.overlay[ev.cpu] = array("q")
            s.extend(((t - self.ctx.t0) // 1000, max(d // 1000, 1), i))

    # async (legacy cursor) updates: commit_tail only programs the planes and arms a timer at
    # vsync - 1 ms; msm_atomic_async_commit then flushes all pending updates of that frame once
    def on_msm_atomic_async_commit_start(self, ev):
        self._hit()
        self.async_open[ev.pid] = (ev.ts, self._st())

    def on_msm_atomic_async_commit_finish(self, ev):
        o = self.async_open.pop(ev.pid, None)
        if o:
            t, st = o
            st.async_flush.add(ev.ts - t, self.ctx.rel(t))
            who = re.sub(r"[:/].*$", "", ev.comm)
            st.async_thread[who] = st.async_thread.get(who, 0) + 1

    def on_msm_atomic_wait_flush_start(self, ev):
        self.wait_open[ev.pid] = (ev.ts, self._st())

    def on_msm_atomic_wait_flush_finish(self, ev):
        o = self.wait_open.pop(ev.pid, None)
        if o:
            o[1].wait.add(ev.ts - o[0], self.ctx.rel(o[0]))

    # ---- hardware programming
    def on_dpu_enc_trigger_flush(self, ev):
        self._hit()
        v = ev.f.get("pending_flush_ret", "0")
        st = self._st()
        st.flush[v] = st.flush.get(v, 0) + 1

    def on_dpu_crtc_setup_mixer(self, ev):
        self._hit()
        f = ev.f
        k = (int(f["plane_id"]), sspp_name(f["sspp"]), int(f["stage"]), fourcc(f["pixel_format"]))
        st = self._st()
        st.planes[k] = st.planes.get(k, 0) + 1

    def on_kms_sspp_rects(self, ev):
        self._hit()
        f = ev.f
        sx, sy = int(f["sx2"]) - int(f["sx1"]), int(f["sy2"]) - int(f["sy1"])
        dx, dy = int(f["dx2"]) - int(f["dx1"]), int(f["dy2"]) - int(f["dy1"])
        k = (sspp_name(f["sspp"]), int(f["rect"]), "%dx%d" % (sx, sy),
             "%dx%d%+d%+d" % (dx, dy, int(f["dx1"]), int(f["dy1"])), (sx, sy) != (dx, dy))
        st = self._st()
        st.rects[k] = st.rects.get(k, 0) + 1

    def on_dpu_crtc_setup_lm_bounds(self, ev):
        self._st().mixers.add(int(ev.f.get("mixer", -1)))

    def _modeset(self, ev, what, detail=""):
        self._hit()
        st = self._st()
        st.modeset[what] = st.modeset.get(what, 0) + 1
        self.seq.append([self.ctx.rel(ev.ts), st.name, what, None, detail or ev.rest[:80]])

    def on_dpu_enc_enable(self, ev):
        self._modeset(ev, "dpu_enc_enable")

    def on_dpu_enc_disable(self, ev):
        self._modeset(ev, "dpu_enc_disable")

    def on_dpu_enc_mode_set(self, ev):
        self._modeset(ev, "dpu_enc_mode_set")

    def on_dpu_crtc_enable(self, ev):
        self._modeset(ev, "dpu_crtc_enable")

    def on_dpu_crtc_disable(self, ev):
        self._modeset(ev, "dpu_crtc_disable")

    def on_dpu_rm_reserve_lms(self, ev):
        self._modeset(ev, "dpu_rm_reserve_lms")

    def on_dpu_rm_reserve_ctls(self, ev):
        self._modeset(ev, "dpu_rm_reserve_ctls")

    def on_dpu_rm_reserve_intf(self, ev):
        self._modeset(ev, "dpu_rm_reserve_intf")

    def on_dpu_perf_crtc_update(self, ev):
        rate = ev.f.get("core_clk_rate")
        if rate:
            self._st().clk.add(int(rate) // 1000000)

    # ---- runtime PM of the display devices (DT names of the mdss children start with "ae")
    def _rpm(self, ev, what):
        n = ev.f.get("name", "")
        if not n.startswith("ae"):
            return
        st = self._st()
        k = (n, what)
        st.rpm[k] = st.rpm.get(k, 0) + 1

    def on_rpm_resume(self, ev):
        self._rpm(ev, "resume")

    def on_rpm_suspend(self, ev):
        self._rpm(ev, "suspend")

    # ---- frames
    def on_drm_vblank_event(self, ev):
        self._st().vblank += 1

    def on_drm_vblank_event_delivered(self, ev):
        self._st().flip_events += 1

    def on_dpu_crtc_frame_event_done(self, ev):
        self._st().frame_done += 1

    def finish(self):
        if self.cur:
            self.cur.t1 = self.ctx.t1
        if self.overlay:
            self.ctx.overlays.append({"name": "kms commit", "labels": self.labels,
                                      "events": "^(msm_atomic|kms_|dpu_|drm_vblank)",
                                      "lanes": {str(c): list(s) for c, s in self.overlay.items()}})

    # ---- report
    def _all_steps(self):
        out = list(self.steps)
        o = self.outside
        if o.tail.n or o.ioctl or o.modeset:
            out.append(o)
        return out

    def headline(self):
        n = sum(s.tail.n for s in self._all_steps())
        ms = sum(1 for s in self._all_steps() if s.modeset.get("dpu_enc_enable") or s.modeset.get("dpu_enc_disable"))
        return [tile("KMS 步骤", len(self.steps), "int"), tile("atomic commit", n, "int"),
                tile("modeset 步骤", ms, "int", "encoder enable/disable")]

    def result(self):
        ctx = self.ctx
        steps = self._all_steps()
        rows = []
        in_steps = sum(((s.t1 or ctx.t1) - s.t0) for s in self.steps)
        for s in steps:
            t1 = s.t1 if s.t1 is not None else ctx.t1
            dur = (t1 - s.t0) if s is not self.outside else max(ctx.window - in_steps, 0)
            io = ", ".join("%s×%d" % (k, v.n) for k, v in sorted(s.ioctl.items(), key=lambda kv: -kv[1].n))
            thr = ", ".join("%s×%d" % kv for kv in sorted(s.tail_thread.items(), key=lambda kv: -kv[1]))
            mod = []
            if s.modeset.get("dpu_enc_disable"):
                mod.append("disable")
            if s.modeset.get("dpu_enc_enable"):
                mod.append("enable")
            if s.power.get("drm_panel_prepare"):
                mod.append("panel on %.0fms" % (s.power["drm_panel_prepare"].max / NS_PER_MS))
            if s.power.get("drm_panel_unprepare"):
                mod.append("panel off")
            sspp = sorted({k[1] for k in s.planes})
            fl = ", ".join("%s" % v for v, _ in sorted(s.flush.items(), key=lambda kv: -kv[1])[:3])
            err = "; ".join("%s %s" % (k, ",".join("%d×%d" % kv for kv in e.items())) for k, e in s.ioctl_err.items())
            lm = "%d LM" % len(s.mixers) if s.mixers else ""
            rows.append([s.name, ctx.rel(s.t0), dur / NS_PER_MS, io, s.tail.n, thr,
                         s.tail.avg / NS_PER_MS, s.tail.max / NS_PER_MS, " / ".join(mod) or "-",
                         s.vblank, s.flip_events, ",".join(sspp), lm, fl, err])
        out = [tiles([
            tile("步骤", len(self.steps), "int", "%s 标记" % ",".join(sorted({s.tag for s in self.steps})) if self.steps else "无标记"),
            tile("atomic commit", sum(s.tail.n for s in steps), "int"),
            tile("modeset", sum(s.modeset.get("dpu_enc_enable", 0) + s.modeset.get("dpu_enc_disable", 0) for s in steps), "int", "encoder enable + disable"),
            tile("用到的 SSPP", len({k[1] for s in steps for k in s.planes}), "int"),
            tile("CTL_FLUSH 种类", len({v for s in steps for v in s.flush}), "int"),
        ])]
        out.append(table("步骤总览", [
            ("step", "步骤", "str"), ("t", "开始 s", "f6"), ("d", "时长 ms", "f1"), ("io", "ioctl", "str"),
            ("n", "commit", "int"), ("thr", "commit 线程", "str"), ("avg", "commit_tail 平均 ms", "f2"),
            ("max", "最大 ms", "f2"), ("ms", "modeset / 电源", "str"), ("vbl", "vblank", "int"),
            ("ev", "flip 事件", "int"), ("sspp", "SSPP", "str"), ("lm", "mixer", "str"), ("fl", "CTL_FLUSH", "str"),
            ("err", "ioctl 错误", "str")], rows, sort=None, desc=False, limit=200,
            note="每一行是 trace_marker 里 <X>_STEP <name> begin..end 之间的事件；commit 线程 = 执行 msm_atomic_commit_tail 的线程"))
        r = []
        for s in steps:
            for k, v in sorted(s.ioctl.items()):
                r.append([s.name, k, v.n, v.avg / NS_PER_MS, (v.min or 0) / NS_PER_MS, v.max / NS_PER_MS,
                          ",".join("%d×%d" % kv for kv in s.ioctl_err.get(k, {}).items())])
        if r:
            out.append(table("ioctl 耗时（kprobe 入口→返回）", [
                ("step", "步骤", "str"), ("k", "ioctl", "str"), ("n", "次数", "int"), ("avg", "平均 ms", "f3"),
                ("min", "最小 ms", "f3"), ("max", "最大 ms", "f3"), ("err", "错误 ret×次", "str")], r,
                sort=None, desc=False, limit=300,
                note="阻塞的 ioctl 包含整个 commit（约一帧）；非阻塞的只包含 check + 排队"))
        r = []
        for s in steps:
            if s.tail.n:
                r.append([s.name, s.tail.n, s.tail_async.get(1, 0),
                          ", ".join("%s×%d" % kv for kv in s.tail_thread.items()),
                          s.tail.avg / NS_PER_MS, s.tail.max / NS_PER_MS,
                          s.wait.avg / NS_PER_MS, s.wait.max / NS_PER_MS,
                          s.async_flush.n, ", ".join("%s×%d" % kv for kv in s.async_thread.items()),
                          ",".join(str(c) for c in sorted(s.clk))])
        if r:
            out.append(table("commit tail", [
                ("step", "步骤", "str"), ("n", "次数", "int"), ("async", "async", "int"),
                ("thr", "线程", "str"), ("avg", "平均 ms", "f2"), ("max", "最大 ms", "f2"),
                ("wavg", "wait_flush 平均 ms", "f2"), ("wmax", "wait_flush 最大 ms", "f2"),
                ("af", "async flush", "int"), ("aft", "async flush 线程", "str"),
                ("clk", "core clk MHz", "str")], r, sort=None, desc=False, limit=200,
                note="msm_atomic_commit_tail_start→finish；wait_flush = 等 flush 被硬件锁存；"
                     "async（legacy 光标）commit 只写寄存器，由 vsync 前 1 ms 的定时器统一 flush（async flush）"))
        r = []
        for s in steps:
            for (pl, sp, stage, fmt), n in sorted(s.planes.items()):
                rects = [k for k in s.rects if k[0] == sp]
                src = ",".join(sorted({k[2] for k in rects})) or "?"
                dst = ",".join(sorted({k[3] for k in rects})) or "?"
                scaled = "是" if any(k[4] for k in rects) else ""
                r.append([s.name, pl, sp, stage, fmt, src, dst, scaled, n])
        if r:
            out.append(table("平面 → SSPP（dpu_crtc_setup_mixer + kms_sspp_rects）", [
                ("step", "步骤", "str"), ("plane", "plane id", "id"), ("sspp", "SSPP", "str"),
                ("stage", "blend stage", "int"), ("fmt", "格式", "str"), ("src", "源 WxH", "str"),
                ("dst", "目标 WxH+x+y", "str"), ("sc", "缩放", "str"), ("n", "次数", "int")], r,
                sort=None, desc=False, limit=300,
                note="虚拟平面：每次 commit 重新分配 SSPP；缩放和 YUV 需要 VIG"))
        r = []
        for s in steps:
            for v, n in sorted(s.flush.items(), key=lambda kv: -kv[1]):
                r.append([s.name, v, flush_decode(_num(v)), n])
        if r:
            out.append(table("CTL_FLUSH（dpu_enc_trigger_flush pending_flush_ret）", [
                ("step", "步骤", "str"), ("v", "值", "str"), ("bits", "含义", "str"), ("n", "次数", "int")],
                r, sort=None, desc=False, limit=300,
                note="active CTL（DPU ≥ 5）的位定义；INTF / MERGE_3D 出现 = 这次带 modeset"))
        r = []
        for s in steps:
            for (dev, what), n in sorted(s.rpm.items()):
                r.append([s.name, dev, what, n])
        if r:
            out.append(table("显示设备 runtime PM（rpm_resume / rpm_suspend 调用次数；设备已经 active 时只是引用计数）", [
                ("step", "步骤", "str"), ("dev", "设备", "str"), ("w", "调用", "str"), ("n", "次数", "int")],
                r, sort=None, desc=False, limit=300))
        if self.seq:
            out.append(table("modeset / 电源时序", [
                ("t", "时间 s", "f6"), ("step", "步骤", "str"), ("what", "事件", "str"),
                ("d", "耗时 ms", "f2"), ("detail", "详情", "str")],
                sorted(self.seq, key=lambda r: r[0]), sort=None, desc=False, limit=500,
                note="tracepoint（dpu_enc_* / dpu_crtc_* / dpu_rm_*）和电源 kprobe（panel / bridge / runtime PM，带耗时）"))
        if self.tail_pts:
            out.append(line("commit_tail 耗时", "ms", [("commit_tail", self.tail_pts)], fmt="f2",
                            note="一帧 ≈ 16.7 ms；几百 ms 的尖峰 = modeset（面板上电、link training）"))
        return out
