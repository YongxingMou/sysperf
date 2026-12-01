#!/usr/bin/env python3
"""
sysperf.py - analyse a trace.dat recorded by sysperf-record.sh.

    sysperf.py analyze <dir|trace.dat> [-o outdir]     # report.html + report.txt + report.json
    sysperf.py serve <outdir> [--port 8000]            # web UI over http
    sysperf.py analyze <dir> --serve                   # both

Only the Python standard library and a host trace-cmd are needed
(../host-install/bin/trace-cmd is used when present).
"""
import argparse
import functools
import http.server
import json
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from spa import engine, render_html, render_text  # noqa: E402


def resolve(path):
    if os.path.isdir(path):
        path = os.path.join(path, "trace.dat")
    if not os.path.exists(path):
        sys.exit("%s not found" % path)
    return path


def serve(outdir, host, port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=outdir)
    httpd = http.server.ThreadingHTTPServer((host, port), handler)
    name = socket.getfqdn() if host in ("0.0.0.0", "") else host
    print("serving %s at http://%s:%d/report.html  (Ctrl+C to stop)" % (outdir, name, port))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


def cmd_analyze(a):
    path = resolve(a.trace)
    outdir = a.outdir or os.path.join(os.path.dirname(os.path.abspath(path)), "report")
    os.makedirs(outdir, exist_ok=True)
    res = engine.run(path, a, log=lambda s: print(s, file=sys.stderr))
    txt = render_text.render(res, a.rows)
    with open(os.path.join(outdir, "report.txt"), "w") as f:
        f.write(txt)
    with open(os.path.join(outdir, "report.json"), "w") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(outdir, "report.html"), "w") as f:
        f.write(render_html.render(res))
    if not a.quiet:
        sys.stdout.write(txt)
    print("\nreport: %s/report.html" % outdir, file=sys.stderr)
    if a.serve:
        serve(outdir, a.host, a.port)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("analyze", help="analyse a trace")
    s.add_argument("trace", help="trace.dat, its directory, or a saved `trace-cmd report -t -R` text")
    s.add_argument("-o", "--outdir", help="output directory (default: <trace dir>/report)")
    s.add_argument("-m", "--modules", help="only these analyzers, comma separated "
                   "(sched,irq,freq,idle,mem,block,wq,gpu,display,kms)")
    s.add_argument("--start", type=float, help="skip the first N seconds")
    s.add_argument("--end", type=float, help="stop N seconds after the trace start")
    s.add_argument("--top", type=int, default=30, help="rows in the Top-N tables")
    s.add_argument("--buckets", type=int, default=400, help="time buckets for heatmaps / rates")
    s.add_argument("--max-slices", type=int, default=600000,
                   help="cap on timeline slices kept for the web UI")
    s.add_argument("--max-events", type=int, default=300000,
                   help="raw events kept for the event list under the CPU timeline (0: none)")
    s.add_argument("--rows", type=int, default=15, help="rows per table in report.txt")
    s.add_argument("--trace-cmd", help="host trace-cmd binary")
    s.add_argument("-q", "--quiet", action="store_true", help="do not print the text report")
    s.add_argument("--serve", action="store_true", help="start the web server afterwards")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8000)
    s = sub.add_parser("serve", help="serve a report directory")
    s.add_argument("outdir")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    if a.cmd == "analyze":
        cmd_analyze(a)
    else:
        serve(os.path.abspath(a.outdir), a.host, a.port)


if __name__ == "__main__":
    main()
