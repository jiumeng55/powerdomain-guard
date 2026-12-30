"""嘉立创EDA专业版官方 CLI（lceda-pro）桥接器。

实测要点（嘉立创EDA专业版 4.1.148）：
- 仅桌面客户端支持 CLI；本机桥接走 localhost，必须清除 HTTP_PROXY/HTTPS_PROXY 并设 NO_PROXY=*。
- invoke 返回顶层 ok:true 只表示 JS 执行完成；内部 Source API 各自返回 ok 字段需检查。
- 只关闭由本桥接器新开的 CLI 会话（--destroy），绝不关闭 origin=user 的既有用户窗口。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import BoardData


class CliError(RuntimeError):
    pass


def find_lceda_executable(explicit: Optional[str] = None) -> str:
    for cand in (
        explicit,
        os.environ.get("LCEDA_PRO_EXE"),
        shutil.which("lceda-pro"),
        shutil.which("easyeda-pro"),
        "D:/software/lceda-pro/lceda-pro.exe",
        "C:/Program Files/lceda-pro/lceda-pro.exe",
        "C:/Program Files (x86)/lceda-pro/lceda-pro.exe",
    ):
        if cand and Path(cand).is_file():
            return str(Path(cand).resolve())
    raise CliError("未找到嘉立创EDA专业版 lceda-pro 可执行文件（需桌面版 v4.1.70+），可设环境变量 LCEDA_PRO_EXE")


def clean_subprocess_env() -> Dict[str, str]:
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env.pop(k, None)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    return env


def extract_json_envelope(stdout: str) -> dict:
    for ln in reversed([ln.strip() for ln in stdout.splitlines() if ln.strip()]):
        if ln.startswith("{") and '"ok"' in ln:
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict) and "ok" in obj:
                    return obj
            except Exception:
                pass
    dec = json.JSONDecoder()
    found = None
    for i, ch in enumerate(stdout):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(stdout, i)
                if isinstance(obj, dict) and "ok" in obj:
                    found = obj
            except Exception:
                pass
    if found is not None:
        return found
    raise CliError(f"无法解析 CLI 输出为 JSON: {stdout[:600]}")


class LcedaCliBridge:
    def __init__(self, executable: Optional[str] = None) -> None:
        self.exe = find_lceda_executable(executable)
        self._owned_sessions: List[str] = []

    def run(self, args: List[str], timeout: float = 90.0) -> dict:
        proc = subprocess.run(
            [self.exe] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=clean_subprocess_env(),
        )
        return extract_json_envelope(proc.stdout)

    def run_checked(self, args: List[str], timeout: float = 90.0) -> Any:
        env = self.run(args, timeout=timeout)
        if not env.get("ok"):
            err = env.get("error") or {}
            raise CliError(f"CLI {args[:2]} 失败: {err.get('code')} {err.get('message')}")
        return env.get("value")

    def doctor(self) -> dict:
        return self.run_checked(["doctor"])

    def mode_query(self) -> str:
        val = self.run_checked(["mode", "query"])
        return str((val or {}).get("mode") or "")

    def list_sessions(self) -> List[dict]:
        return list(self.run_checked(["session", "list"]) or [])

    def open_project(self, project_path: str, headless: bool = True, mode: str = "half_offline") -> str:
        target = str(Path(project_path).resolve()).replace("\\", "/").lower()
        for s in self.list_sessions():
            sp = s.get("path")
            if sp and str(sp).replace("\\", "/").lower() == target and s.get("status") in (None, "alive"):
                return str(s["sessionId"])
        val = self.run_checked(
            ["open", "--path", str(Path(project_path).resolve()), "--headless", "true" if headless else "false", "--mode", mode],
            timeout=180.0,
        )
        sid = str(val["sessionId"])
        self._owned_sessions.append(sid)
        # 轮询等待工程真正加载到当前会话工作区（官方 open 立即返回 sessionId，工程异步加载）
        deadline = __import__("time").time() + 60.0
        import time as _time
        while _time.time() < deadline:
            try:
                ready = self.invoke(sid, "const p = await eda.dmt_Project.getCurrentProjectInfo(); return !!(p && p.uuid);", timeout_ms=20000)
                if ready:
                    return sid
            except Exception:
                pass
            _time.sleep(0.8)
        raise CliError(f"会话 {sid} 在 60 秒内未成功加载工程: {project_path}（请确认 .eprj3 文件名与所在目录名一致）")

    def invoke(self, session_id: str, code: str, args: Optional[dict] = None, timeout_ms: int = 120000) -> Any:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False)
        try:
            tmp.write(code)
            tmp.close()
            cmd_args = ["invoke", "--session", session_id, "--code-file", tmp.name, "--timeout", str(timeout_ms)]
            if args is not None:
                cmd_args += ["--args", json.dumps(args, ensure_ascii=False)]
            return self.run_checked(cmd_args, timeout=timeout_ms / 1000.0 + 30.0)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    def close_owned(self) -> None:
        for sid in list(self._owned_sessions):
            try:
                self.run(["session", "close", "--session", sid, "--destroy"], timeout=30.0)
            except Exception:
                pass
        self._owned_sessions.clear()

    def fetch_live_board_data(self, session_id: str, project_path: str) -> BoardData:
        from .esch_parser import load_from_netlist

        code = r"""
const cur = await eda.dmt_Project.getCurrentProjectInfo();
if (!cur) throw new Error('当前会话未打开工程');
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
if (!schs || !schs.length) throw new Error('工程内无原理图');
const targetSch = schs[0];
const page = targetSch.page[0];
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.activateDocument(tabId);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });

const attrs = await eda.sch_PrimitiveAttribute.getAll();
const compsAll = await eda.sch_PrimitiveComponent.getAll();
const compIds = compsAll.map(c => c.getState_PrimitiveId());
const desByCid = {};
for (const c of compsAll) desByCid[c.getState_PrimitiveId()] = c.getState_Designator();
const byParent = {};
for (const a of attrs) {
  const p = a.parentPrimitiveId || a.parentId;
  if (!p || !a.key) continue;
  (byParent[p] = byParent[p] || {})[a.key] = a.value;
}
const pinTypesByDes = {};
for (const [p, kv] of Object.entries(byParent)) {
  if (kv['Pin Type'] === undefined || kv['Pin Number'] === undefined) continue;
  const cid = compIds.find(id => p.startsWith(id));
  if (!cid || !desByCid[cid]) continue;
  const des = desByCid[cid];
  (pinTypesByDes[des] = pinTypesByDes[des] || {})[String(kv['Pin Number'])] = String(kv['Pin Type']);
}

const f = await eda.sch_ManufactureData.getNetlistFile('guard_live.net', 'JLCEDA');
const netJson = f ? JSON.parse(await f.text()) : { components: {} };
return {
  netlist: netJson,
  pinTypesByDes,
  projectUuid: cur.uuid,
  schematicName: targetSch.name,
  pageName: page.name
};
"""
        val = self.invoke(session_id, code, timeout_ms=120000)
        board = load_from_netlist(val["netlist"], project_path=project_path, pin_types=val.get("pinTypesByDes") or {})
        board.schematic_name = val.get("schematicName") or ""
        board.page_name = val.get("pageName") or ""
        board.project_id = val.get("projectUuid") or ""
        return board

    def sch_drc(self, session_id: str) -> dict:
        code = r"""
const v = await eda.sch_Drc.check(true, false, true);
const arr = Array.isArray(v) ? v : [];
const counts = { fatalError: 0, error: 0, warn: 0 };
for (const item of arr) {
  const t = item.type || 'warn';
  counts[t] = (counts[t] || 0) + 1;
}
return { total: arr.length, counts, items: arr.slice(0, 50) };
"""
        return self.invoke(session_id, code, timeout_ms=120000)
