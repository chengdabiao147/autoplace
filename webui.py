"""本地设置界面：零依赖 http.server + 单页 HTML。

只监听 127.0.0.1，端口随机。打开设置时启动，窗口关掉后不会自动停（下次复用同一端口）。
"""

import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import i18n

BASE = os.path.dirname(os.path.abspath(__file__))
UI_FILE = os.path.join(BASE, "ui.html")


class _Handler(BaseHTTPRequestHandler):
    server_version = "AutoPlace"

    # 由外部注入的回调（默认值仅为类型占位，实际都由 SettingsServer.start 覆盖）
    get_state = staticmethod(lambda: {})
    apply_config = staticmethod(lambda data: False)
    rescan = staticmethod(lambda: [])
    restart_admin = None
    export_config = staticmethod(lambda: {})
    import_config = None
    update_scan_dirs = None
    diagnose = None
    undo_config = None
    diagnostics = None
    adopt_orphan = None
    token = ""

    def log_message(self, format, *args):
        pass  # 不往控制台刷日志

    def _authorized(self):
        """只放行带了本次随机令牌的请求，防止本机任意进程改配置。"""
        if not self.token:
            return True
        q = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        return (q == self.token or
                self.headers.get("X-AutoPlace-Token") == self.token)

    def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        # error 字段是直接给设置页 toast 显示的，按当前界面语言翻译
        if isinstance(obj, dict) and isinstance(obj.get("error"), str):
            obj = dict(obj, error=i18n.t(obj["error"]))
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/favicon.ico":
            # 图标不含任何用户信息，且浏览器请求 favicon 不会带 ?token=，
            # 所以必须在鉴权之前放行，否则页面只能显示浏览器默认的“地球”图标。
            try:
                with open(os.path.join(BASE, "icon.ico"), "rb") as f:
                    self._send(200, f.read(), "image/x-icon")
            except OSError:
                self._send(204, b"")
            return
        if not self._authorized():
            self._send(403, "forbidden", "text/plain; charset=utf-8")
            return
        if path in ("/", "/index.html"):
            try:
                with open(UI_FILE, "rb") as f:
                    html = f.read()
                self._send(200, html, "text/html; charset=utf-8")
            except OSError:
                self._send(500, i18n.t("ui.html 缺失"), "text/plain; charset=utf-8")
            return
        if path == "/api/state":
            try:
                self._json(self.get_state())
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if path == "/api/config/export":
            try:
                cfg = self.export_config()
                name = "autoplace-config-%s.json" % time.strftime("%Y%m%d-%H%M%S")
                body = json.dumps(cfg, ensure_ascii=False, indent=2)
                self._send(200, body, "application/json; charset=utf-8", {
                    "Content-Disposition": 'attachment; filename="%s"' % name,
                })
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if path == "/api/diagnose":
            try:
                self._json(self.diagnose() if self.diagnose else {"windows": []})
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if path == "/api/diagnostics":
            try:
                q = parse_qs(urlparse(self.path).query)
                sanitized = (q.get("full", ["0"])[0] != "1")
                data = self.diagnostics(sanitized) if self.diagnostics else {}
                name = "autoplace-diagnostics-%s.json" % time.strftime("%Y%m%d-%H%M%S")
                body = json.dumps(data, ensure_ascii=False, indent=2)
                self._send(200, body, "application/json; charset=utf-8", {
                    "Content-Disposition": 'attachment; filename="%s"' % name,
                })
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        if not self._authorized():
            self._send(403, "forbidden", "text/plain; charset=utf-8")
            return
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if path == "/api/config":
            try:
                data = json.loads(raw.decode("utf-8"))
                ok = self.apply_config(data)
                self._json({"ok": bool(ok)})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return
        if path == "/api/rescan":
            try:
                self._json({"ok": True, "apps": self.rescan()})
            except Exception as e:
                self._json({"ok": False, "error": str(e), "apps": []})
            return
        if path == "/api/config/import":
            try:
                data = json.loads(raw.decode("utf-8"))
                if self.import_config is None:
                    raise RuntimeError(i18n.t("当前版本不支持导入"))
                self._json(self.import_config(data))
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return
        if path == "/api/restart-admin":
            try:
                ok = bool(self.restart_admin and self.restart_admin())
                self._json({"ok": ok})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return
        if path == "/api/undo":
            try:
                self._json(self.undo_config() if self.undo_config else {"ok": False})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return
        if path == "/api/adopt_orphan":
            try:
                data = json.loads(raw.decode("utf-8"))
                if self.adopt_orphan is None:
                    raise RuntimeError(i18n.t("当前版本不支持该操作"))
                self._json(self.adopt_orphan(data))
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return
        if path == "/api/scan_dirs":
            try:
                data = json.loads(raw.decode("utf-8"))
                if self.update_scan_dirs is None:
                    raise RuntimeError(i18n.t("当前版本不支持自定义扫描目录"))
                self._json(self.update_scan_dirs(data))
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return
        self._send(404, "not found", "text/plain")


class SettingsServer:
    """起一个本地 HTTP 服务供设置页使用。

    get_state()  -> dict(monitors, apps, config)
    apply_config(data) -> bool
    rescan()     -> list(apps)
    """

    def __init__(self, get_state, apply_config, rescan,
                 restart_admin=None, export_config=None, import_config=None,
                 update_scan_dirs=None, diagnose=None, undo_config=None,
                 diagnostics=None, adopt_orphan=None, version=""):
        self._get_state = get_state
        self._apply = apply_config
        self._rescan = rescan
        self._restart_admin = restart_admin
        self._export_config = export_config
        self._import_config = import_config
        self._update_scan_dirs = update_scan_dirs
        self._diagnose = diagnose
        self._undo_config = undo_config
        self._diagnostics = diagnostics
        self._adopt_orphan = adopt_orphan
        self.version = version
        self.httpd = None
        self.port = 0
        self.token = ""
        self._thread = None

    def start(self):
        """启动服务，返回端口；已在运行则直接复用。"""
        if self.httpd:
            return self.port

        self.token = secrets.token_urlsafe(24)
        handler = type("Handler", (_Handler,), {
            "server_version": "AutoPlace/" + self.version if self.version else "AutoPlace",
            "token": self.token,
            "get_state": staticmethod(lambda: self._get_state()),
            "apply_config": staticmethod(lambda d: self._apply(d)),
            "rescan": staticmethod(lambda: self._rescan()),
            "restart_admin": staticmethod(
                lambda: self._restart_admin() if self._restart_admin else False),
            "export_config": staticmethod(
                lambda: self._export_config() if self._export_config else {}),
            "import_config": staticmethod(
                lambda d: self._import_config(d) if self._import_config else {"ok": False}),
            "update_scan_dirs": staticmethod(
                lambda d: self._update_scan_dirs(d) if self._update_scan_dirs
                else {"ok": False, "error": i18n.t("当前版本不支持自定义扫描目录")}),
            "diagnose": staticmethod(
                lambda: self._diagnose() if self._diagnose else {"windows": []}),
            "undo_config": staticmethod(
                lambda: self._undo_config() if self._undo_config else {"ok": False}),
            "diagnostics": staticmethod(
                lambda sanitized=True: (self._diagnostics(sanitized)
                                        if self._diagnostics else {})),
            "adopt_orphan": staticmethod(
                lambda d: (self._adopt_orphan(d) if self._adopt_orphan
                           else {"ok": False, "error": i18n.t("当前版本不支持")})),
        })
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever,
                                        name="autoplace-http", daemon=True)
        self._thread.start()
        return self.port

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/"

    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
            self.port = 0
