"""Self-contained report.html: CSS, JS and the analysis JSON inlined (works offline)."""
import html
import json
import os

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def render(res):
    css = open(os.path.join(WEB, "app.css")).read()
    js = open(os.path.join(WEB, "app.js")).read()
    data = json.dumps(res, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    title = "sysperf - %s" % os.path.basename(os.path.dirname(res["trace"]))
    return ("<!doctype html>\n<html lang=\"zh\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            "<title>%s</title>\n<style>\n%s</style>\n</head>\n<body>\n"
            "<div class=\"viz-root\" id=\"app\"></div>\n"
            "<script id=\"sysperf-data\" type=\"application/json\">%s</script>\n"
            "<script>\n%s</script>\n</body>\n</html>\n") % (html.escape(title), css, data, js)
