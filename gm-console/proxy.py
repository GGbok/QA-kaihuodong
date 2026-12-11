#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GM 控制台本地代理

作用：
  1) 静态提供同目录文件（index.html 等）
  2) 接收页面发来的 POST /gm，转发到真实 GM 网关，绕开浏览器 CORS 限制
     —— 网关不返回 Access-Control-Allow-Origin，浏览器直连必被预检拦，所以这一层是必需的
  3) /records 记录「开活动 -> actid」，跨端口 / 跨页面共享（预览面板和 8899 不是同一个
     localStorage，靠 localhost 的这份文件才不会丢）
  4) /act/* 与 /hot/* 转发到 logweb 后台（热更、活动实例查询）；后台不可用时页面降级

用法：
  python proxy.py
  python proxy.py --port 8899 --target http://10.0.0.244:10001
  python proxy.py --lw-user 账号 --lw-pass 密码
"""
import argparse
import base64
import http.client
import http.cookiejar
import http.cookies
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_TARGET = "http://10.0.0.244:10002"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REC_FILE = os.path.join(BASE_DIR, "records.json")
REC_LOCK = threading.Lock()
REC_MAX = 300

# ---------------- 日志：自己写 proxy.log ----------------
# pythonw.exe 下 sys.stdout / sys.stderr 是 None，任何 print 都会直接抛异常把进程带走；
# 而用 cmd /c "... >> proxy.log 2>&1" 包一层，窗口一关或 cmd 被连带收走时日志里什么都没留下。
# 所以这里自己接管：有控制台就同时打到控制台，没有就只写文件，并且逐行 flush。
class _Tee:
    def __init__(self, *streams):
        self.streams = [s for s in streams if s is not None]

    def write(self, s):
        for st in self.streams:
            try:
                st.write(s)
                st.flush()
            except Exception:
                pass
        return len(s)

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except Exception:
                pass

    def fileno(self):
        for st in self.streams:
            try:
                return st.fileno()
            except Exception:
                pass
        raise OSError("no fileno")

    def isatty(self):
        return False


def _setup_logging():
    path = os.path.join(BASE_DIR, "proxy.log")
    try:
        if os.path.getsize(path) > 2 * 1024 * 1024:      # 超过 2MB 就转存一份
            os.replace(path, path + ".1")
    except OSError:
        pass
    try:
        f = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return
    sys.stdout = _Tee(getattr(sys, "stdout", None), f)
    sys.stderr = _Tee(getattr(sys, "stderr", None), f)
    print("[%s] ---- proxy.py 启动 pid=%d ----"
          % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid()))


_setup_logging()

# ---------------- 界面状态共享（ui_state.json） ----------------
# 问题：http://127.0.0.1:8899/ 与「本地文件 / 预览面板」不是同一个 origin，
# localStorage 各存一份 → 两边打开的标签页、选中的网关/活动、已填 uid 都不一样，
# 看着就像「进度不同步」。这里用代理做单一来源：页面启动前拉一次、之后写一次。
# 只存页面自己的 UI 键（gm.*），账号密码/登录会话一律不进来。
UI_STATE_FILE = os.path.join(BASE_DIR, "ui_state.json")
UI_LOCK = threading.Lock()
UI_STATE_MAX_KEYS = 80
UI_STATE_SKIP = ("login", "sess", "statsync")      # 键名里含这些词的直接丢掉


# ---------------- 热更：走 logweb 后台（Jenkins 服务账号在后台，页面不接触凭据） ----------------
# 页面 -> 本地代理 -> 10.0.0.122:8787 -> Jenkins（logweb 服务账号）
LOGWEB_BASE = os.environ.get("LOGWEB_BASE", "http://10.0.0.122:8787").rstrip("/")
# 凭据不写死在代码里：启动时用 --lw-user/--lw-pass 或环境变量 LOGWEB_USER/LOGWEB_PASS 传入。
# 都为空时不使用服务账号，只按登录用户的会话工作。
LOGWEB_USER = os.environ.get("LOGWEB_USER", "")
LOGWEB_PASS = os.environ.get("LOGWEB_PASS", "")
LOGWEB_COOKIE = os.environ.get("LOGWEB_COOKIE", "")   # 可选：整条会话 Cookie
LOGWEB_MAX_UPLOAD = 1024 * 1024 * 1024

_lw_lock = threading.Lock()
_lw_cookies = {}
_lw_logged = [False]
_lw_user = [""]     # 空＝用服务账号；非空＝用登录用户的会话，失效就必须重新登录

# ---------------- 控制台登录门：账号拿 logweb 后台真实验证 ----------------
# 页面 -> /auth/login -> POST 10.0.0.122:8787/api/auth/login -> 拿到该用户自己的会话
# 验证通过后：1) 发 gm_session 给页面；2) 代理改用这组会话跑热更/活动诊断。
# 后台连不上时才回落到本地账号（--login-user/--login-pass），避免后台挂掉全盘不可用。
# 后台连不上时是否允许本地备用账号登录：默认留空＝不启用（禁止登录）。
# 需要离线兜底时用 --login-user/--login-pass 或 GM_LOGIN_USER/GM_LOGIN_PASS 显式传入。
LOCAL_LOGIN_USER = os.environ.get("GM_LOGIN_USER", "")
LOCAL_LOGIN_PASS = os.environ.get("GM_LOGIN_PASS", "")
SESS_TTL = int(os.environ.get("GM_SESSION_TTL", "43200"))   # 12 小时

_SESS = {}
_sess_lock = threading.Lock()


def _new_token():
    return secrets.token_urlsafe(32)


def sess_create(user, mode):
    tok = _new_token()
    now = time.time()
    with _sess_lock:
        for k in [k for k, v in _SESS.items() if v["exp"] < now]:
            _SESS.pop(k, None)
        _SESS[tok] = {"user": user, "mode": mode, "exp": now + SESS_TTL}
    return tok


def sess_get(tok):
    if not tok:
        return None
    now = time.time()
    with _sess_lock:
        s = _SESS.get(tok)
        if not s:
            return None
        if s["exp"] < now:
            _SESS.pop(tok, None)
            return None
        return s


def sess_drop(tok):
    if not tok:
        return
    with _sess_lock:
        _SESS.pop(tok, None)


def lw_login_as(user, pwd):
    """用给定账号登录 logweb，返回 (code, cookie_jar|None, raw)。不动全局会话。"""
    body = json.dumps({"username": user, "password": pwd}).encode("utf-8")
    req = urllib.request.Request(LOGWEB_BASE + "/api/auth/login", data=body, method="POST",
                                headers={"Content-Type": "application/json",
                                         "User-Agent": "gm-console/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            raw, code = r.read(), r.status
            cks = r.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as e:
        return e.code, None, e.read()[:400]
    except Exception:
        return 0, None, b""
    try:
        ok = bool(json.loads(raw.decode("utf-8", "replace")).get("ok"))
    except Exception:
        ok = False
    if not ok:
        return code, None, raw
    jar = {}
    for item in cks:
        c = http.cookies.SimpleCookie()
        try:
            c.load(item)
        except Exception:
            continue
        for k, m in c.items():
            jar[k] = m.value
    return code, (jar or None), raw


def login_verify(user, pwd):
    """真实验证登录。返回 (ok, mode, msg)。mode: backend=后台验证 / offline=后台不可达走本地账号。"""
    if not user or not pwd:
        return False, "", "账号和密码都要填"
    code, jar, _raw = lw_login_as(user, pwd)
    if code == 0:
        if LOCAL_LOGIN_USER and user == LOCAL_LOGIN_USER and pwd == LOCAL_LOGIN_PASS:
            return True, "offline", ""
        if LOCAL_LOGIN_USER:
            return False, "", "连不上后台 %s，本地备用账号也不对" % LOGWEB_BASE
        return False, "", "连不上登录后台：%s" % LOGWEB_BASE
    if jar:
        with _lw_lock:
            _lw_cookies.clear()
            _lw_cookies.update(jar)
            _lw_logged[0] = True
            _lw_user[0] = user
        return True, "backend", ""
    if code in (400, 401, 403):
        return False, "", "账号或密码不对（后台拒绝，HTTP %s）" % code
    return False, "", "后台登录失败（HTTP %s）" % code


def lw_cookie_header():
    return "; ".join("%s=%s" % (k, v) for k, v in _lw_cookies.items())


def _lw_absorb(resp):
    try:
        raw = resp.headers.get_all("Set-Cookie") or []
    except Exception:
        return
    for item in raw:
        c = http.cookies.SimpleCookie()
        try:
            c.load(item)
        except Exception:
            continue
        for k, m in c.items():
            _lw_cookies[k] = m.value


def lw_call(path, data=None, headers=None, method=None, timeout=30):
    url = path if path.startswith("http") else LOGWEB_BASE + path
    hdrs = {"User-Agent": "gm-console/1.0"}
    ck = lw_cookie_header()
    if ck:
        hdrs["Cookie"] = ck
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            _lw_absorb(r)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        _lw_absorb(e)
        return e.code, e.read()
    except Exception as e:
        return 0, str(e).encode("utf-8")


def lw_login(force=False):
    """用固定服务账号登录 logweb 后台，拿会话；页面永远看不到这组账号。"""
    with _lw_lock:
        if _lw_logged[0] and not force:
            return True
        if _lw_user[0]:
            # 当前跑的是用户自己的会话：失效就让它重新登录，别拿服务账号顶上去
            return False
        if not LOGWEB_COOKIE and not (LOGWEB_USER and LOGWEB_PASS):
            print("[hot] 未配置后台账号：热更上传 / 活动状态查询不可用（用 --lw-user/--lw-pass）",
                  flush=True)
            return False
        if LOGWEB_COOKIE:
            for part in LOGWEB_COOKIE.replace("\n", ";").split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    _lw_cookies[k.strip()] = v.strip()
            _lw_logged[0] = bool(_lw_cookies)
            return _lw_logged[0]
        body = json.dumps({"username": LOGWEB_USER, "password": LOGWEB_PASS}).encode("utf-8")
        code, raw = lw_call("/api/auth/login", data=body,
                            headers={"Content-Type": "application/json"},
                            method="POST", timeout=15)
        ok = False
        if code == 200:
            try:
                ok = bool(json.loads(raw.decode("utf-8", "replace")).get("ok"))
            except Exception:
                ok = False
        _lw_logged[0] = ok
        if ok:
            print("[hot] 已登录后台 %s（%s）" % (LOGWEB_BASE, LOGWEB_USER), flush=True)
        else:
            print("[hot] 后台登录失败 %s HTTP %s" % (LOGWEB_BASE, code), flush=True)
        return ok


def lw_json(path, method=None, payload=None, timeout=30, retry=True):
    data, headers = None, {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    code, raw = lw_call(path, data=data, headers=headers, method=method, timeout=timeout)
    if code == 401 and retry:
        if _lw_user[0]:
            with _lw_lock:
                _lw_cookies.clear()
                _lw_logged[0] = False
                _lw_user[0] = ""
            return code, {"error": "登录会话已失效：请在控制台重新登录"}
        lw_login(force=True)
        return lw_json(path, method=method, payload=payload, timeout=timeout, retry=False)
    try:
        return code, json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return code, {"raw": raw.decode("utf-8", "replace")[:400]}


def lw_meta():
    """读「传包（热更）」job 的元信息：服务器列表、默认值、上传上限。"""
    code, d = lw_json("/api/maintain/jenkins/a1-package-hotfix/meta")
    if code != 200 or not isinstance(d, dict) or d.get("error"):
        return {"ok": False, "status": code,
                "error": "读取后台 job 失败（HTTP %s）" % code}
    return {
        "ok": True,
        "base": d.get("base_url"),
        "job": d.get("job"),
        "url": d.get("url"),
        "last": d.get("last_build"),
        "servers": d.get("servers") or [],
        "serverDefault": d.get("server_default") or "",
        "maxBytes": d.get("max_upload_bytes") or LOGWEB_MAX_UPLOAD,
        "hints": d.get("hints") or {},
        "params": d.get("parameters") or [],
    }


class Handler(SimpleHTTPRequestHandler):
    target = DEFAULT_TARGET

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=BASE_DIR, **kw)

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-GM-Target, X-GM-Token, X-GM-Session")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    # ---------- 登录门 ----------
    def _auth_token(self):
        """会话令牌：优先 X-GM-Session 头（跨源/文件打开），其次 Cookie（同源页面）。"""
        tok = (self.headers.get("X-GM-Session") or "").strip()
        if tok:
            return tok
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip() == "gm_session":
                    return v.strip()
        return ""

    def _auth_sess(self):
        return sess_get(self._auth_token())

    def _auth_gate(self):
        s = self._auth_sess()
        if s:
            return s
        self._json({"ok": False, "needLogin": True,
                    "error": "未登录：请先在控制台登录（账号同 logweb 后台）"}, 401)
        return None

    def _auth_state(self):
        s = self._auth_sess()
        if not s:
            self._json({"ok": False, "needLogin": True, "error": "未登录"}, 401)
            return
        self._json({"ok": True, "user": s["user"], "mode": s["mode"],
                    "expires": int(s["exp"]), "ttl": SESS_TTL,
                    "backend": LOGWEB_BASE})

    def _auth_login(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            d = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            d = {}
        user = str(d.get("username") or "").strip()
        pwd = str(d.get("password") or "")
        ok, mode, msg = login_verify(user, pwd)
        if not ok:
            print("[auth] 登录失败 user=%s：%s" % (user or "（空）", msg), flush=True)
            self._json({"ok": False, "user": user, "error": msg}, 401)
            return
        tok = sess_create(user, mode)
        body = json.dumps({"ok": True, "user": user, "mode": mode,
                           "token": tok, "ttl": SESS_TTL, "message": msg},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie",
                         "gm_session=%s; HttpOnly; Path=/; SameSite=Lax; Max-Age=%d"
                         % (tok, SESS_TTL))
        self._cors()
        self.end_headers()
        self.wfile.write(body)
        print("[auth] 登录成功 user=%s mode=%s" % (user, mode), flush=True)

    def _auth_logout(self):
        tok = self._auth_token()
        sess_drop(tok)
        with _lw_lock:                      # 退出连后台会话一起清，不留给下一个人
            _lw_cookies.clear()
            _lw_logged[0] = False
            _lw_user[0] = ""
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "gm_session=; HttpOnly; Path=/; SameSite=Lax; Max-Age=0")
        self._cors()
        self.end_headers()
        self.wfile.write(body)
        print("[auth] 已退出", flush=True)

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _load_recs():
        try:
            with open(REC_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _save_recs(recs):
        tmp = REC_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(recs, f, ensure_ascii=False, indent=1)
        os.replace(tmp, REC_FILE)

    # ---------- 界面状态：跨 origin 共享 ----------
    @staticmethod
    def _load_ui_state():
        try:
            with open(UI_STATE_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _save_ui_state(d):
        tmp = UI_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, UI_STATE_FILE)

    def end_headers(self):
        """所有响应禁用缓存：静态 index.html 改动后浏览器/预览面板立刻拿到新代码。
        SimpleHTTPRequestHandler.send_head() 内部已调 end_headers()，只能在这里统一加。"""
        try:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        except Exception:
            pass
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/health"):
            self._json({"ok": True, "service": "gm-console-proxy", "defaultTarget": self.target,
                        "hot": True, "auth": True, "state": True, "v": 4})
            return
        if path == "/auth/state":
            self._auth_state()
            return
        if path.startswith("/hot/"):
            if not self._auth_gate():
                return
            self._hot_get()
            return
        if path.startswith("/act/"):
            if not self._auth_gate():
                return
            self._act_get()
            return
        if path == "/state":
            # 故意不放登录门：页面在登录之前就得先拿到 UI 状态。
            # 安全性靠只绑 127.0.0.1 + 入库前过滤 login/sess 键。
            with UI_LOCK:
                d = self._load_ui_state()
            self._json({"ok": True, "ts": d.get("ts") or 0, "keys": d.get("keys") or {}})
            return
        if path == "/records":
            if not self._auth_gate():
                return
            with REC_LOCK:
                recs = self._load_recs()
            self._json({"ok": True, "records": recs})
            return
        super().do_GET()

    # ---------- 活动状态（只读，走 logweb 后台的 gm/activity/status） ----------
    def _act_get(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/act/envs":
            self._act_envs()
            return
        if u.path == "/act/status":
            env_id = (q.get("env") or [""])[0].strip()
            raw_pid = (q.get("pid") or ["0"])[0]
            try:
                pid = int(raw_pid)
            except Exception:
                pid = 0
            t_raw = (q.get("type") or [""])[0]
            st_raw = (q.get("subType") or [""])[0]
            t = int(t_raw) if t_raw.isdigit() else None
            st = int(st_raw) if st_raw.isdigit() else None
            self._act_status(env_id, pid, t, st)
            return
        if u.path == "/act/scan":
            env_id = (q.get("env") or [""])[0].strip()
            raw = (q.get("pids") or [""])[0]
            pids = []
            for part in re.split(r"[^0-9]+", raw):
                if part.isdigit():
                    pids.append(int(part))
            self._act_scan(env_id, pids)
            return
        self._json({"ok": False, "error": "unknown /act endpoint"}, 404)

    def _act_envs(self):
        ok = lw_login()
        code, d = lw_json("/api/servers") if ok else (0, None)
        if code != 200 or not isinstance(d, list):
            self._json({"ok": False, "status": code, "error": "拉不到后台环境列表",
                        "backend": LOGWEB_BASE})
            return
        envs = [{"id": e.get("id"), "name": e.get("name"), "host": e.get("host"),
                 "label": e.get("label"), "zone": e.get("zone")}
                for e in d if e.get("id")]
        self._json({"ok": True, "envs": envs, "count": len(envs)})

    def _act_status(self, env_id, pid, type_=None, subtype=None):
        if not env_id or (pid <= 0 and (type_ is None or subtype is None)):
            self._json({"ok": False, "error": "参数不全：env 必填，pid 或 type+subType 至少给一组"})
            return
        t = type_ if type_ is not None else pid // 1000000
        st = subtype if subtype is not None else (pid // 1000) % 1000
        if not lw_login():
            self._json({"ok": False, "error": "本地代理登录后台失败：%s" % LOGWEB_BASE})
            return
        path = "/api/gm/activity/status?env_id=%s&type=%d&subType=%d" % (
            urllib.parse.quote(env_id), t, st)
        if pid > 0:
            path += "&pid=%d" % pid
        code, d = lw_json(path, timeout=40)
        if code != 200 or not isinstance(d, dict):
            self._json({"ok": False, "status": code, "error": "后台查询失败（HTTP %s）" % code})
            return
        a = d.get("activity") or None
        act = None
        if isinstance(a, dict):
            act = {
                "actid": a.get("actid"), "pid": a.get("pid"),
                "state": a.get("state"), "state_name": a.get("state_name"),
                "start_time": a.get("start_time"), "end_time": a.get("end_time"),
                "start_time_str": a.get("start_time_str"), "end_time_str": a.get("end_time_str"),
                "show_end_str": a.get("show_end_str"),
            }
        self._json({
            "ok": True,
            "env": env_id,
            "pid": pid,
            "type": t,
            "subType": st,
            "is_cross": bool(d.get("is_cross")),
            "found": bool(d.get("found")),
            "summary": d.get("summary") or {},
            "activity": act,
            "kids": d.get("main_kids") or d.get("kids") or [],
            "server_time_str": d.get("server_time_str"),
            "outweb": (d.get("outweb") or {}).get("url"),
            "state_names": d.get("state_names") or {},
        })

    # ---------- 全量扫描：把在跑的活动实例（actid，跨服 + 单服）一次读全 ----------
    def _act_scan(self, env_id, pids):
        """按「玩法」(type/subType) 逐个问后台，汇总在跑的实例（跨服 + 单服）。
        只读：只调 gm/activity/status，不发任何写命令。"""
        if not env_id:
            self._json({"ok": False, "error": "缺少 env 参数"})
            return
        fams, seen = [], set()
        for pid in pids:
            if pid <= 0:
                continue
            f = (pid // 1000000, (pid // 1000) % 1000)
            if not f[0] or f in seen:
                continue
            seen.add(f)
            fams.append(f)
        if not fams:
            self._json({"ok": False, "error": "没有可扫描的 pid（活动配置表为空？）"})
            return
        if not lw_login():
            self._json({"ok": False, "error": "本地代理登录后台失败：%s" % LOGWEB_BASE})
            return
        t0 = time.time()

        def one(f):
            t, st = f
            code, d = lw_json("/api/gm/activity/status?env_id=%s&type=%d&subType=%d"
                              % (urllib.parse.quote(env_id), t, st), timeout=60)
            return f, code, d

        got = {}
        try:
            with ThreadPoolExecutor(max_workers=min(6, len(fams))) as ex:
                for f, code, d in ex.map(one, fams):
                    got[f] = (code, d)
        except Exception as e:
            self._json({"ok": False, "error": "扫描失败：%s" % e})
            return

        insts, fam_rows, errs, by_actid = [], [], [], {}
        for f in fams:
            t, st = f
            code, d = got.get(f, (0, None))
            row = {"type": t, "subType": st, "is_cross": False, "found": False,
                   "count": 0, "summary": "", "error": ""}
            if code != 200 or not isinstance(d, dict):
                row["error"] = "后台查询失败（HTTP %s）" % code
                errs.append("type %d/%d → HTTP %s" % (t, st, code))
                fam_rows.append(row)
                continue
            row["is_cross"] = bool(d.get("is_cross"))
            row["found"] = bool(d.get("found"))
            row["summary"] = (d.get("summary") or {}).get("label") or ""
            fallback = [int(x) for x in (d.get("main_kids") or d.get("kids") or [])
                        if isinstance(x, int)]
            # 候选实例 (实例, 来源, 指定 kids)
            #   跨服：cross_instances[] + activity，kids 由实例成员解析
            #   单服：game_nodes[] 每个节点各有一份活动，kids 就是该节点的服
            cand = []
            if row["is_cross"]:
                for ci in (d.get("cross_instances") or []):
                    if isinstance(ci, dict) and ci.get("actid"):
                        cand.append((ci, "跨服实例", None))
                a = d.get("activity")
                if isinstance(a, dict) and a.get("actid"):
                    cand.append((a, "主实例", None))
            else:
                for n in (d.get("game_nodes") or []):
                    if not isinstance(n, dict):
                        continue
                    a = n.get("activity")
                    if not isinstance(a, dict) or not a.get("actid"):
                        continue
                    nk = [int(x) for x in (n.get("kids") or []) if isinstance(x, int)]
                    if not nk and isinstance(n.get("main_kid"), int):
                        nk = [n["main_kid"]]
                    cand.append((a, "本服实例", nk or None))
                if not cand:
                    for m in (d.get("matches_debug") or []):
                        if isinstance(m, dict) and m.get("actid"):
                            cand.append((m, "本服实例", None))
            n_open = set()
            for a, src, own_kids in cand:
                if a.get("state") == 5:
                    continue          # 已结束的历史实例不列
                actid = int(a.get("actid"))
                n_open.add(actid)
                kids = self._inst_kids(a, own_kids if own_kids else fallback)
                if actid in by_actid:
                    prev = by_actid[actid]
                    if len(kids) > len(prev["kids"]):
                        prev["kids"] = kids
                    continue
                nodeids = a.get("member_nodeids") or []
                if not nodeids and a.get("nodeid") is not None:
                    nodeids = [a.get("nodeid")]
                it = {
                    "actid": actid,
                    "pid": a.get("pid"),
                    "type": t,
                    "subType": st,
                    "is_cross": row["is_cross"],
                    "state": a.get("state"),
                    "state_name": a.get("state_name"),
                    "start_time_str": a.get("start_time_str"),
                    "end_time_str": a.get("end_time_str"),
                    "next_state_name": a.get("next_state_name"),
                    "next_state_end_str": a.get("next_state_end_str"),
                    "kids": kids,
                    "nodeids": nodeids,
                    "source": src,
                }
                by_actid[actid] = it
                insts.append(it)
            row["count"] = len(n_open)
            fam_rows.append(row)

        insts.sort(key=lambda x: (x["type"], x["subType"], x["actid"]))
        self._json({
            "ok": True,
            "env": env_id,
            "families": fam_rows,
            "instances": insts,
            "count": len(insts),
            "scanned": len(fams),
            "errors": errs,
            "took_ms": int((time.time() - t0) * 1000),
            "backend": LOGWEB_BASE,
        })

    @staticmethod
    def _inst_kids(inst, fallback):
        """实例涉及的区服：成员主服 → 成员 kids → 该玩法整组 kids。"""
        out = [int(x) for x in (inst.get("member_main_kids") or []) if isinstance(x, int)]
        if not out:
            for m in (inst.get("members") or []):
                if not isinstance(m, dict):
                    continue
                if isinstance(m.get("main_kid"), int):
                    out.append(m["main_kid"])
                out.extend([int(x) for x in (m.get("kids") or []) if isinstance(x, int)])
        if not out:
            out = list(fallback or [])
        return sorted(set(out))

    def _hot_get(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        p = u.path

        if p == "/hot/health" or p == "/hot/servers":
            ok = lw_login()
            meta = lw_meta() if ok else {"ok": False}
            body = {
                "ok": bool(ok and meta.get("ok")),
                "backend": LOGWEB_BASE,
                "user": LOGWEB_USER,
                "job": meta.get("job"),
                "jobUrl": meta.get("url"),
                "servers": meta.get("servers") or [],
                "serverDefault": meta.get("serverDefault") or "",
                "maxBytes": meta.get("maxBytes") or LOGWEB_MAX_UPLOAD,
                "hints": meta.get("hints") or {},
                "last": meta.get("last"),
                "error": None if (ok and meta.get("ok")) else (
                    "连不上后台 %s（本地代理登录失败）" % LOGWEB_BASE if not ok
                    else meta.get("error")),
            }
            self._json(body)
            return

        if p == "/hot/queue":
            qid = (q.get("id") or [""])[0]
            lw_login()
            code, d = lw_json("/api/maintain/jenkins/queue/" + urllib.parse.quote(qid))
            self._json({"ok": code == 200, "status": code, "data": d})
            return

        if p == "/hot/build":
            n = (q.get("n") or [""])[0]
            lw_login()
            code, d = lw_json("/api/maintain/jenkins/build/" + urllib.parse.quote(n))
            self._json({"ok": code == 200, "status": code, "data": d})
            return

        self._json({"ok": False, "error": "unknown /hot endpoint"}, 404)

    def _hot_parse(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception as e:
            self._json({"ok": False, "error": "bad json: %s" % e}, 400)
            return
        lw_login()
        code, d = lw_json("/api/maintain/jenkins/a1-package-hotfix/parse",
                          method="POST",
                          payload={"hotfix_steps": payload.get("hotfix_steps") or ""})
        self._json({"ok": code == 200, "status": code, "data": d})

    def _hot_upload(self):
        """把浏览器发来的 multipart 原样流式转发给后台，不在内存里攒整包。"""
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._json({"ok": False, "error": "没有收到上传内容"}, 400)
            return
        if length > LOGWEB_MAX_UPLOAD:
            self._json({"ok": False, "error": "文件太大，上限 %d MB" % (LOGWEB_MAX_UPLOAD // 1048576)}, 413)
            return
        ctype = self.headers.get("Content-Type") or "multipart/form-data"
        if not lw_login():
            self._json({"ok": False,
                        "error": "本地代理登录后台失败：%s" % LOGWEB_BASE}, 502)
            return
        parsed = urllib.parse.urlparse(LOGWEB_BASE)
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=1800)
        try:
            conn.putrequest("POST", "/api/maintain/jenkins/a1-package-hotfix/build")
            conn.putheader("Content-Type", ctype)
            conn.putheader("Content-Length", str(length))
            conn.putheader("User-Agent", "gm-console/1.0")
            ck = lw_cookie_header()
            if ck:
                conn.putheader("Cookie", ck)
            conn.endheaders()
            left = length
            while left > 0:
                chunk = self.rfile.read(min(262144, left))
                if not chunk:
                    break
                conn.send(chunk)
                left -= len(chunk)
            resp = conn.getresponse()
            code = resp.status
            body = resp.read()
        except Exception as e:
            self._json({"ok": False, "error": "上传失败：%s" % e}, 502)
            return
        finally:
            try:
                conn.close()
            except Exception:
                pass
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            data = {"raw": body.decode("utf-8", "replace")[:400]}
        print("[hot] upload -> HTTP %s queue=%s" % (code, (data or {}).get("queue_id")), flush=True)
        self._json({"ok": code in (200, 201, 202), "status": code, "data": data})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/auth/login":
            self._auth_login()
            return
        if path == "/auth/logout":
            self._auth_logout()
            return
        if self.path.startswith("/hot/upload"):
            if not self._auth_gate():
                return
            self._hot_upload()
            return
        if self.path.startswith("/hot/parse"):
            if not self._auth_gate():
                return
            self._hot_parse()
            return
        if path == "/state":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "bad json: %s" % e}, 400)
                return
            keys = body.get("keys") if isinstance(body, dict) else None
            if not isinstance(keys, dict):
                self._json({"ok": False, "error": "missing keys"}, 400)
                return
            clean = {}
            for k, v in list(keys.items())[:UI_STATE_MAX_KEYS]:
                k = str(k)
                lk = k.lower()
                if not k.startswith("gm."):
                    continue
                if any(w in lk for w in UI_STATE_SKIP):
                    continue
                clean[k] = str(v)
            try:
                ts = int(body.get("ts") or 0)
            except Exception:
                ts = 0
            ts = ts or int(time.time() * 1000)
            with UI_LOCK:
                cur = self._load_ui_state()
                if (cur.get("ts") or 0) > ts:      # 别拿旧快照盖掉新的
                    self._json({"ok": True, "stale": True,
                                "ts": cur.get("ts") or 0, "keys": cur.get("keys") or {}})
                    return
                self._save_ui_state({"ts": ts, "keys": clean})
            print("[state] saved %d keys ts=%s" % (len(clean), ts), flush=True)
            self._json({"ok": True, "ts": ts})
            return
        if path == "/records":
            if not self._auth_gate():
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                rec = json.loads(raw.decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "bad json: %s" % e}, 400)
                return
            key = str(rec.get("key") or "").strip()
            if not key:
                self._json({"ok": False, "error": "missing key"}, 400)
                return
            with REC_LOCK:
                recs = self._load_recs()
                recs[key] = rec
                if len(recs) > REC_MAX:
                    ordered = sorted(recs.items(), key=lambda kv: kv[1].get("ts") or 0)
                    recs = dict(ordered[-REC_MAX:])
                self._save_recs(recs)
            print("[rec] %s -> actid=%s" % (key, rec.get("actid")), flush=True)
            self._json({"ok": True})
            return
        if not self.path.startswith("/gm"):
            self.send_error(404, "only /gm and /records are handled")
            return
        if not self._auth_gate():
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b"{}"
        target = (self.headers.get("X-GM-Target") or self.target).rstrip("/") + "/"
        try:
            parsed = json.loads(body.decode("utf-8") or "{}")
            print("-> %s  cmd=%s" % (target, parsed.get("cmd")), flush=True)
        except Exception:
            pass

        req = urllib.request.Request(
            target,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
                code = resp.status
        except urllib.error.HTTPError as e:
            data = e.read()
            code = e.code
        except Exception as e:
            msg = json.dumps({"success": False, "errorMessage": "proxy: %s" % e}, ensure_ascii=False)
            self.send_response(502)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self._cors()
            self.end_headers()
            self.wfile.write(msg.encode("utf-8"))
            return

        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self._cors()
        self.end_headers()
        self.wfile.write(data)


def probe_running(port):
    """端口上是否已经跑着本代理：有就返回 /health 内容，没有/是别人占着返回 None。"""
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/health" % port,
                                     headers={"User-Agent": "gm-console/1.0"})
        with urllib.request.urlopen(req, timeout=1.5) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
        if isinstance(j, dict) and j.get("service") == "gm-console-proxy":
            return j
    except Exception:
        return None
    return None


def main():
    global LOGWEB_BASE, LOGWEB_USER, LOGWEB_PASS, LOGWEB_COOKIE
    global LOCAL_LOGIN_USER, LOCAL_LOGIN_PASS, SESS_TTL
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--target", default=DEFAULT_TARGET, help="默认网关，页面可覆盖")
    ap.add_argument("--lw-base", default=LOGWEB_BASE, help="logweb 后台地址（持 Jenkins 服务账号）")
    ap.add_argument("--lw-user", default=LOGWEB_USER, help="后台服务账号（页面登录后会被用户会话覆盖）")
    ap.add_argument("--lw-pass", default=LOGWEB_PASS, help="后台服务账号密码")
    ap.add_argument("--lw-cookie", default=LOGWEB_COOKIE, help="直接指定后台会话 Cookie（可选）")
    ap.add_argument("--login-user", default=LOCAL_LOGIN_USER,
                    help="后台连不上时允许登录的本地账号（填空＝后台挂掉就不让登录）")
    ap.add_argument("--login-pass", default=LOCAL_LOGIN_PASS, help="本地备用账号密码")
    ap.add_argument("--session-ttl", type=int, default=SESS_TTL, help="登录会话有效期（秒，默认 12 小时）")
    args = ap.parse_args()
    Handler.target = args.target
    LOGWEB_BASE = args.lw_base.rstrip("/")
    LOGWEB_USER = args.lw_user
    LOGWEB_PASS = args.lw_pass
    LOGWEB_COOKIE = args.lw_cookie
    LOCAL_LOGIN_USER = args.login_user
    LOCAL_LOGIN_PASS = args.login_pass
    SESS_TTL = max(60, args.session_ttl)
    prev = probe_running(args.port)
    if prev:
        print("端口 %d 上已经有本代理在跑（v%s，auth=%s），这次不再启动。"
              % (args.port, prev.get("v", "?"), prev.get("auth")))
        print("  页面直接用 http://127.0.0.1:%d/ 就行。" % args.port)
        print("  要换新代码：先双击「停止代理.vbs」，再启动。")
        return 0
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as e:
        print("绑定 127.0.0.1:%d 失败：%s" % (args.port, e))
        print("  端口被别的程序占着，或另一个代理实例还活着。先双击「停止代理.vbs」再启动。")
        return 1
    print("GM 控制台: http://127.0.0.1:%d/" % args.port)
    print("默认网关: %s" % args.target)
    print("登录门: 账号由 %s 真实验证；后台不可达时才用本地账号 %s"
          % (LOGWEB_BASE, LOCAL_LOGIN_USER or "（无，禁止登录）"))
    if LOGWEB_COOKIE or (LOGWEB_USER and LOGWEB_PASS):
        print("热更后台: %s  (默认账号 %s，用户登录后改用其会话)" % (LOGWEB_BASE, LOGWEB_USER or "（用 Cookie）"))
    else:
        print("热更后台: 未配置账号 —— 热更上传/Jenkins 不可用；开活动、预检降级为「未检查」")
    print("Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    return 0


if __name__ == "__main__":
    sys.exit(main())
