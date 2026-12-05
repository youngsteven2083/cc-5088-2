"""独立图形入口的服务端：标准库 HTTP 服务 + JSON API + 单页画布静态资源。

启动：``python3 run_gui.py``（或 ``python3 -m pollination.web``）。
仅绑定 127.0.0.1；图形界面为 webui/ 下的零依赖 HTML/JS/SVG。
"""
from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote

from .scenarios import BUILTIN_SCENARIOS, scenario_summaries, get_scenario
from .model import Scenario
from .engine import run_scenario
from .reference import compare_result, audit_result, reference_edges
from .practice import run_practice_report
from .ledger import run_replay_report, script_catalog
from . import samples as samples_mod

WEBUI_DIR = Path(__file__).resolve().parent / "webui"


def reference_overview() -> dict:
    cases = []
    all_ok = True
    for sid, sc in BUILTIN_SCENARIOS.items():
        for policy in ("fcfs", "optimal"):
            result = run_scenario(sc, policy=policy)
            cmp = compare_result(sc, result)
            problems = audit_result(sc, result)
            ok = cmp["match"] and not problems
            all_ok = all_ok and ok
            cases.append({
                "scenario_id": sid,
                "policy": policy,
                "engine_edges": cmp["engine_count"],
                "reference_edges": cmp["reference_count"],
                "match": cmp["match"],
                "audit_problems": problems,
                "ok": ok,
            })
    return {"all_ok": all_ok, "cases": cases}


class PollinationHandler(BaseHTTPRequestHandler):
    server_version = "PollinationGUI/1.0"

    def log_message(self, fmt: str, *args) -> None:  # 静默常规访问日志
        return

    # -- 基础工具 ---------------------------------------------------------
    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, path: Path) -> None:
        if not path.is_file() or not path.resolve().is_relative_to(WEBUI_DIR.resolve()):
            self._send_json({"error": f"静态资源不存在: {path.name}"}, status=404)
            return
        body = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix in (".html", ".js", ".css"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    # -- 路由 -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path in ("/", "/index.html"):
                self._send_static(WEBUI_DIR / "index.html")
                return
            if path in ("/app.js", "/styles.css", "/favicon.svg"):
                self._send_static(WEBUI_DIR / path.lstrip("/"))
                return
            if path.startswith("/api/"):
                self._route_api_get(path)
                return
            self._send_json({"error": "not found", "path": path}, status=404)
        except Exception as exc:  # 边界统一返回 JSON 错误
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=500)

    def do_POST(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()
            if path == "/api/simulate":
                self._api_simulate(body)
            elif path == "/api/practice/run":
                self._send_json(run_practice_report())
            elif path == "/api/ledger/replay":
                self._send_json(run_replay_report(body))
            elif path == "/api/samples/save":
                self._api_save_sample(body)
            else:
                self._send_json({"error": "unknown POST route", "path": path}, status=404)
        except Exception as exc:
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=500)

    def _route_api_get(self, path: str) -> None:
        if path == "/api/health":
            self._send_json({"ok": True, "service": "pollination-gui"})
            return
        if path == "/api/scenarios":
            self._send_json({"scenarios": scenario_summaries(),
                             "samples": samples_mod.list_samples()})
            return
        if path == "/api/practice":
            self._send_json(run_practice_report())
            return
        if path == "/api/reference":
            self._send_json(reference_overview())
            return
        if path == "/api/ledger/scripts":
            self._send_json({"scripts": script_catalog()})
            return
        if path == "/api/samples":
            self._send_json({"samples": samples_mod.list_samples()})
            return
        if path.startswith("/api/sample/"):
            name = path[len("/api/sample/"):]
            self._send_json(samples_mod.load_sample(name))
            return
        if path.startswith("/api/scenario/"):
            sid = path[len("/api/scenario/"):]
            self._send_json({"scenario": get_scenario(sid).to_dict()})
            return
        self._send_json({"error": "unknown api route", "path": path}, status=404)

    def _api_simulate(self, body: dict) -> None:
        scenario_dict = body.get("scenario")
        if not scenario_dict:
            raise ValueError("缺少 scenario 字段")
        scenario = Scenario.from_dict(scenario_dict)
        policy = body.get("policy") or scenario.default_policy
        combo_id = body.get("combo_id") or None
        group_ids = body.get("group_ids")
        result = run_scenario(scenario, policy=policy, combo_id=combo_id,
                              group_ids=group_ids)
        cmp = compare_result(scenario, result)
        problems = audit_result(scenario, result)
        self._send_json({
            "result": result.to_dict(),
            "reference": {
                "match": cmp["match"],
                "engine_count": cmp["engine_count"],
                "reference_count": cmp["reference_count"],
                "only_in_engine": cmp["only_in_engine"],
                "only_in_reference": cmp["only_in_reference"],
            },
            "audit_problems": problems,
        })

    def _api_save_sample(self, body: dict) -> None:
        name = body.get("name") or "未命名样例"
        scenario_dict = body.get("scenario")
        if not scenario_dict:
            raise ValueError("缺少 scenario 字段")
        scenario = Scenario.from_dict(scenario_dict)
        policy = body.get("policy") or scenario.default_policy
        combo_id = body.get("combo_id") or None
        group_ids = body.get("group_ids")
        result = run_scenario(scenario, policy=policy, combo_id=combo_id,
                              group_ids=group_ids)
        path = samples_mod.save_sample(name, scenario, result=result)
        self._send_json({"ok": True, "file": path.name, "path": str(path),
                         "summary": samples_mod._envelope_summary(path)})


def build_server(port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), PollinationHandler)


def serve_forever(port: int = 8765, open_browser: bool = True) -> int:
    httpd = build_server(port)
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print("=" * 72)
    print("授粉配对图形工作台已启动（独立图形入口）")
    print(f"  图形界面: {url}")
    print("  练习断言: python3 run_practice.py")
    print("  命令行:   python3 -m pollination.cli list")
    print("  按 Ctrl+C 停止服务")
    print("=" * 72)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_forever())
