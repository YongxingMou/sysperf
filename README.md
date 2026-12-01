# sysperf — 基于 trace-cmd 的系统级性能采集与分析

板子上用 `trace-cmd` 采集 ftrace 事件，同时把 `/proc` 计数器周期性写进 `trace_marker`；
PC 上用 Python 解析 `trace.dat`，生成文本报告和一个离线可用的 Web 报告（单个 HTML 文件）。
不依赖 Perfetto 等外部工具，PC 端只需要 Python 3 标准库和一个 host 版 `trace-cmd`
（默认用 `../host-install/bin/trace-cmd`）。

```
板子  sysperf-record.sh ──trace-cmd record──> /sysperf/<name>/{trace.dat,meta.txt,stat.txt}
                │ 采样 meminfo/vmstat/PSI/stat/RSS -> trace_marker（和事件同一时钟）
PC    sysperf.py analyze ──trace-cmd report -R──> 各分析模块 ──> report.html / report.txt / report.json
```

## 目录

| 路径 | 说明 |
|---|---|
| `sysperf-record.sh` | 板端采集脚本（busybox sh 即可） |
| `bin/trace-cmd` | 静态 arm64 trace-cmd（strip 过），由 `../trace-cmd` 交叉编译 |
| `sysperf.py` | PC 端入口：`analyze` / `serve` |
| `spa/` | 分析器：`reader.py` 解析、`core.py` 框架、`analyzers/*.py` 各模块、`web/` 前端 |
| `board/t3k.py` | 通过 t3000 bridge 操作板子：`shell` / `bg` / `push` / `pull` |
| `board/run.py` | 一键：推送 → 板上录制 → 拉回 → 分析 |
| `board/mix.sh` | 测试负载：stress-ng + dd 读 UFS + modetest 翻页 |
| `board/kms_steps.sh` | KMS 测试负载：运行 `kms_steps`（atomic：modeset、翻页、overlay、缩放、移动、关闭、退出），用 `--push` 推送程序 |
| `board/modetest_steps.sh` | KMS 测试负载：libdrm modetest 9 步（legacy SETCRTC / PAGE_FLIP / SETPLANE / 缩放 / 光标，atomic 平面 / NV12 / 阻塞翻页） |
| `data/<name>/` | 拉回来的数据，`report/` 下是报告 |

## 快速使用（hamoa-evk，经 t3000 bridge）

```bash
export PATH=/local/mnt/workspace/yyj/python_env/venv/bin:$PATH
cd /local/mnt/workspace/yyj/develop_linux/git-repository/Talos_repository/github/tools/sysperf

python board/run.py idle -- -t 10                       # 空载 10 秒，默认模块
python board/run.py mix --workload board/mix.sh -- -m all   # 跑负载脚本，全部模块
python board/run.py ui --serve -- -m sched,gpu,display -t 20     # 采完直接起 Web 服务
python board/run.py kp --workload board/mix.sh -- -m sched,display -k 'p:my_commit msm_atomic_commit_tail' -k 'r:my_commit_ret msm_atomic_commit_tail'
# KMS 提交路径，按测试步骤分析（测试程序用 --push 一起推到 /sysperf_bin）
python board/run.py kms --workload board/kms_steps.sh --push <path>/kms_steps -- -m sched,irq,kms -b 32768
python board/run.py modetest --workload board/modetest_steps.sh --push <path>/modetest:/sysperf_bin/modetest -- -m sched,irq,kms -b 65536
```

`--push LOCAL[:REMOTE]` 可以重复，把测试程序、数据等推到板上（默认 `/sysperf_bin/<文件名>`，并 `chmod 755`）。

采集时长：带 `--workload` 时等于负载脚本的运行时间（`-t` 不起作用，`mix.sh` 约 9 秒）；
不带时由 `-t` 决定，默认 10 秒。`run.py` 最多等 `--timeout` 秒（默认 600，写在 `--` 前面）。

## 查看结果

`run.py` 跑完会自动分析，结果在 `data/<name>/`：`trace.dat`、`meta.txt`、`stat.txt`，
报告在 `data/<name>/report/`：`report.html`、`report.txt`、`report.json`。下面以 `kp` 为例：

1. 终端里直接看文本报告

   ```bash
   cd /local/mnt/workspace/yyj/develop_linux/git-repository/Talos_repository/github/tools/sysperf
   less data/kp/report/report.txt
   grep -A20 "my_commit 次数" data/kp/report/report.txt     # 只看 kprobe 配对结果
   ```

2. 浏览器打开 Web 报告（推荐）

   浏览器能访问这台机器的文件时（比如 Windows 上通过 `Z:\` 共享），直接打开这个文件，数据都内嵌在里面，离线可用：

   ```
   Z:\yyj\git-repository\Talos_repository\github\tools\sysperf\data\kp\report\report.html
   ```

3. 起 HTTP 服务远程看

   ```bash
   export PATH=/local/mnt/workspace/yyj/python_env/venv/bin:$PATH
   cd /local/mnt/workspace/yyj/develop_linux/git-repository/Talos_repository/github/tools/sysperf
   python sysperf.py serve data/kp/report --port 8000
   # 浏览器打开 http://<这台 Linux 的 IP>:8000/report.html ，Ctrl+C 停止
   ```

   也可以在 `run.py` 的 `--` 前面加 `--serve`，采完直接起服务。

不用重新录就能换参数再分析，比如只看前 3 秒：`python sysperf.py analyze data/kp --end 3`。

## 板端采集

```
sysperf-record.sh [-t sec] [-m mods] [-e sys:evt]... [-k kprobe]... [-o dir] [-b kb] [-i ms] [-r ms] [-- command]
```

| 模块 | 事件 | 板上额外采样 |
|---|---|---|
| `sched` | sched_switch / waking / wakeup(_new) / migrate / fork / exec / exit, task_rename | — |
| `irq` | irq_handler_entry/exit, softirq_entry/exit | — |
| `freq` | cpu_frequency, cpu_frequency_limits | 启动时每个 CPU 的当前频率、policy、cluster |
| `idle` | cpu_idle | cpuidle state 名字 |
| `mem` | vmscan 直接回收 / kswapd、compaction、oom mark_victim | meminfo、vmstat、/proc/stat、PSI（每 `-i` ms），进程 RSS（每 `-r` ms） |
| `block` | block_rq_issue / complete | — |
| `wq` | workqueue_execute_start/end | — |
| `gpu` | drm_msm_gpu: submit / retired / freq / suspend / resume / gem_shrink | — |
| `display` | drm_vblank_event, dpu kms_commit / kickoff / frame_done / timeout / underrun / core clk | — |
| `kms` | `display` 的全部事件，加上 msm atomic commit_tail / wait_flush / async_commit、dpu crtc_setup_mixer / lm_bounds / plane_disable / enc_trigger_flush / enc_enable / enc_disable / crtc_enable / crtc_disable / rm_reserve / perf_crtc_update、drm vblank_event_delivered、rpm suspend / resume | 自动创建 kprobe（见下） |
| `syscall` | raw_syscalls（量大，`all` 不包含） | — |

- `kms` 模块自动创建的 kprobe（入口 `kms_<函数>`，返回 `kms_<函数>_ret`，带 `ret`）：
  KMS ioctl（`drm_mode_atomic_ioctl`、`setcrtc`、`setplane`、`page_flip_ioctl`、`cursor_ioctl`、
  `obj_set_property_ioctl`、`rmfb_ioctl`、`getconnector`、`drm_release`），面板 / eDP bridge / DP link 电源
  （`drm_panel_prepare/enable/disable/unprepare`、`msm_edp_bridge_atomic_enable/disable`、`msm_dp_ctrl_on_link/stream`），
  runtime PM（`dpu_runtime_suspend/resume`、`mdss_runtime_suspend/resume`），以及
  `kms_sspp_rects`（`dpu_hw_sspp_setup_rects` 的 SSPP 编号和源 / 目标矩形）。
  `dpu_crtc_setup_mixer` 的矩形是 `struct drm_rect`，trace-cmd 解不出来，所以用这个 kprobe 补。
  它按结构体偏移取值（`pipe->sspp` 在 0，`multirect_index` 在 8，`sspp->idx` 在 24），
  `dpu_hw_sspp.h` 里这几个结构体改了布局时要同步修改。内核里没有的符号会跳过，记进 `missing_events`
- 测试步骤：负载往 trace_marker 写 `<X>_STEP <名字> begin` / `<X>_STEP <名字> end`（如 `KMS_STEP`、`MT_STEP`），
  `kms` 分析会按步骤切开统计
- 当前内核里没有的事件会自动跳过，并写进 `meta.txt` 的 `missing_events`
- `-e` 可以追加任意已存在的事件；没有专门分析模块的事件，会出现在「事件 / Probes」页：触发频率曲线、次数、字段样例
- `-k '<kprobe_events 行>'` 可重复：录制前创建 kprobe 并自动 `-e`，录完再删掉。例：
  `-k 'p:my_commit msm_atomic_commit_tail state=$arg1:x64' -k 'r:my_commit_ret msm_atomic_commit_tail'`。
  `xxx` 和 `xxx_ret` / `_return` / `_exit` / `_end` 在同一线程上会自动配对，给出函数耗时分布和最慢 Top N
- **不要在录制过程中删除 kprobe / 动态事件**：删除时内核会清空整个 ring buffer，trace-cmd 还没读走的数据会全部丢失。
  用 `-k` 的话，删除会放到录制结束以后
- 在 trace 里打点：`echo 'xxx' > /sys/kernel/tracing/trace_marker`，打的点出现在「事件」页
- `trace-cmd record` 会把 top instance 的 tracer 切回 nop（启动参数里的 function_graph 会被停掉），
  `instances/*` 不受影响

## 报告内容

| 页面 | 内容 |
|---|---|
| 概览 | 各模块关键指标、采集信息、解析警告 |
| CPU / 调度 | CPU 利用率热力图、各 CPU 利用率、**CPU 时间线**、线程表（运行时间、被抢占次数、唤醒延迟、抢占等待、D 状态、迁移）、按名称汇总、唤醒延迟 / 抢占等待分布和 Top N、最长 D 状态 |
| 中断 | 硬中断 / 软中断次数、耗时、占 CPU 比例、频率曲线、最长单次处理 |
| CPU 频率 / Idle | 各 policy 频率曲线、频点停留时间、idle 状态占比 |
| 内存 | 可用内存曲线、内存构成、缺页 / 回收速率、PSI、meminfo/vmstat 表、/proc/stat CPU 占比、进程 RSS（最大、增长最多）、直接回收、OOM |
| 块设备 IO | 按设备 / 操作统计、吞吐曲线、延迟分布、最慢请求 |
| Workqueue | 按函数的次数 / 总时间 / 最大时间、最长单次执行 |
| GPU | GPU 忙碌率、频率、按进程的 submit 和 GPU 时间、submit→retire 延迟 |
| 显示 | vblank 刷新率和间隔、kickoff→frame done、DPU core clock、underrun / timeout |
| KMS 提交（按步骤） | 每个 `<X>_STEP` 步骤：ioctl 次数和耗时（kprobe 配对）、commit 次数、执行 commit_tail 的线程、阻塞 / 异步、commit_tail 和 wait_flush 耗时、async（光标）flush、modeset / 面板 / runtime PM 时序（带耗时）、平面 → SSPP（格式、源 / 目标尺寸、是否缩放）、mixer 数、CTL_FLUSH（按位解码）、显示设备 rpm 调用、vblank 和 flip 事件；CPU 时间线上多一条「kms commit」细条 |
| 事件 / Probes | 所有事件计数、未分析事件（kprobe 等）、trace_marker、ring buffer 丢失 |

交互：
- 时间线：滚轮缩放，拖动平移，双击复位；可以按名称或 PID 高亮任务；鼠标悬停显示任务、开始时间和时长
- 表格：点表头排序，支持过滤、CSV 导出；带「… s」的时间列可以点击，会跳到时间线上的对应位置，并标出那一段
- 热力图：点格子跳到时间线的对应时间段
- 折线图：拖选放大，双击复位；每个图下面都有「数据表」
- 主题：跟随系统 / 浅色 / 深色

## 分析选项

```
sysperf.py analyze <dir|trace.dat> [-o outdir] [-m sched,irq,...] [--start S] [--end S]
                   [--top 30] [--buckets 400] [--max-slices 600000] [--serve]
```

`--start/--end` 只分析一段时间窗口（单位秒，从 trace 开始算）；trace 很大时，`--max-slices` 限制时间线上保留的切片数。
参考速度：200 万个事件约 15 秒，生成的 HTML 约 7.5MB。

## 新增分析模块

在 `spa/analyzers/` 下新建一个文件，然后在 `analyzers/__init__.py` 里 import 它：

```python
from ..core import Analyzer, Stat, register, tiles, tile, table, line

@register
class MyProbe(Analyzer):
    name = "myprobe"          # sysperf.py -m 用的名字
    title = "我的 probe"       # Web 导航栏标题
    order = 80

    def __init__(self, ctx):
        super().__init__(ctx)
        self.lat = Stat()

    def on_myprobe(self, ev):              # 事件名 = 方法名去掉 on_
        self.lat.add(int(ev.f["delta"]))   # ev.ts(ns) ev.cpu ev.pid ev.comm ev.f(字段 dict)

    def has_data(self):
        return self.lat.n > 0

    def result(self):
        return [tiles([tile("次数", self.lat.n, "int"), tile("最大", self.lat.max / 1000, "us")])]
```

`mark_<kind>(ev, fields)` 处理 sysperf 采样写进来的 `sysperf <kind> k=v ...` marker；
定义了 `user_mark(ev, text)` 的分析器还会收到其它所有 trace_marker 文本（`kms` 用它切分测试步骤）。
事件名在运行时才确定时（例如按列表生成的 kprobe），可以重载 `handlers()` 返回 `{事件名: 函数}`。
可用的 widget 有：`tiles`、`table`、`line`、`bars`、`hist`、`stack`、`heatmap`、`text`，
Web 和文本报告会自动渲染，不需要写前端代码。

## 编译 bin/trace-cmd

`bin/` 不进 git，需要时从 `../trace-cmd` 交叉编译一个静态 arm64 版本，依赖用 `../arm64-sysroot` 里的
libtraceevent / libtracefs / libzstd 静态库：

```bash
cd /local/mnt/workspace/yyj/develop_linux/git-repository/Talos_repository/github/tools/trace-cmd
SR=$(realpath ../arm64-sysroot/usr)
PKG_CONFIG_LIBDIR=$SR/lib64/pkgconfig:$SR/lib/pkgconfig \
make CROSS_COMPILE=aarch64-linux-gnu- CC=aarch64-linux-gnu-gcc AR=aarch64-linux-gnu-ar \
  NO_PYTHON=1 NO_AUDIT=1 LDFLAGS="-static" EXTRA_CFLAGS="-I$SR/include" -j$(nproc) trace-cmd
mkdir -p ../sysperf/bin
aarch64-linux-gnu-strip -o ../sysperf/bin/trace-cmd tracecmd/trace-cmd
```

## 内核配置

板子内核需要的选项（`arch/arm64/configs/defconfig`）。缺了某个事件时，采集脚本会自动跳过，
并在 `meta.txt` 的 `missing_events` 里列出来，报告里对应页面不会出现。

| 选项 | 用途 | 缺了会怎样 |
|---|---|---|
| `CONFIG_FTRACE=y` | ftrace / tracefs 总开关 | 完全不能用 |
| `CONFIG_FUNCTION_TRACER=y`（或任一 tracer） | 选中 `TRACING` / `EVENT_TRACING`，tracepoint 才能录 | 所有事件都没有 |
| `CONFIG_KPROBES=y` `CONFIG_KPROBE_EVENTS=y` | `-k` / `kprobe_events` | 不能加 kprobe |
| `CONFIG_PSI=y`（不要开 `PSI_DEFAULT_DISABLED`） | `/proc/pressure/*`，内存页的 PSI | 内存页没有 PSI |
| `CONFIG_FTRACE_SYSCALLS=y` | `syscall` 模块 | 没有 raw_syscalls |
| `CONFIG_UPROBES=y` `CONFIG_UPROBE_EVENTS=y` | 用户态 uprobe（可选） | 不能加 uprobe |
| `CONFIG_SCHED_TRACER=y` `CONFIG_TRACER_SNAPSHOT=y` | wakeup 延迟 tracer 和 snapshot（可选，手动调试用） | 无影响 |
| `CONFIG_HIST_TRIGGERS=y` | hist trigger / `trace-cmd sqlhist`（可选） | 无影响 |
| `CONFIG_CPU_FREQ=y` | `freq` 模块（`power:cpu_frequency`） | 没有频率页 |
| `CONFIG_CPU_IDLE=y` | `idle` 模块（`power:cpu_idle`）；cmdline 里 `cpuidle.off=1` 时只能看到一个状态 | idle 页不完整 |
| `CONFIG_COMPACTION=y` | `compaction` 事件 | 没有内存规整统计 |
| `CONFIG_DRM_MSM=y/m` | `gpu`、`display` 模块（`drm_msm_gpu`、`dpu` 事件） | 没有 GPU / 显示页 |
| `CONFIG_IKCONFIG_PROC=y` | 在板子上用 `zcat /proc/config.gz` 确认配置（可选） | — |

`sched`、`irq`、`workqueue`、`block`、`vmscan`、`oom` 这几类事件，只要打开了 `EVENT_TRACING` 就有，不需要单独的选项。

当前 defconfig 末尾有两个临时块（不要提交）：

```
# ---- cb0 debug (temporary, do not commit) ----
CONFIG_FTRACE=y
CONFIG_FUNCTION_TRACER=y
CONFIG_FUNCTION_GRAPH_TRACER=y
CONFIG_FUNCTION_GRAPH_RETVAL=y
CONFIG_DYNAMIC_FTRACE=y
CONFIG_KPROBES=y
CONFIG_KPROBE_EVENTS=y
CONFIG_BOOT_CONFIG=y ...          # light_flow 的 bootconfig，sysperf 不需要
CONFIG_BOOTTIME_TRACING=y
CONFIG_HIST_TRIGGERS=y
# ---- sysperf (temporary, do not commit) ----
CONFIG_PSI=y
CONFIG_SCHED_TRACER=y
CONFIG_FTRACE_SYSCALLS=y
CONFIG_TRACER_SNAPSHOT=y
CONFIG_UPROBES=y
CONFIG_UPROBE_EVENTS=y
```

上游 defconfig 里是 `# CONFIG_FTRACE is not set`，所以 FTRACE 必须写在后面覆盖它
（`make defconfig` 会报 `override: reassigning to symbol FTRACE` 警告，这是正常的）。
如果去掉 cb0 debug 块，至少要把 `FTRACE`、`FUNCTION_TRACER`、`KPROBES`、`KPROBE_EVENTS`
挪到 sysperf 块里。

在板子上确认：

```bash
zcat /proc/config.gz | grep -E "CONFIG_(FTRACE|KPROBE_EVENTS|PSI|FTRACE_SYSCALLS)="
ls /proc/pressure                        # PSI
ls /sys/kernel/tracing/events            # 可用的事件
```
