"""Local browser pairing and scoped access to workspace snapshots."""

import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
from ipaddress import ip_address
from secrets import token_urlsafe
from urllib.parse import parse_qsl, urlsplit


EXTENSION_ID = re.compile(r"[a-p]{32}")
SECRET = re.compile(r"[A-Za-z0-9_-]{22,64}")
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}")
URL_SECRET = re.compile(
    r"(?:access[_-]?token|refresh[_-]?token|id[_-]?token|token|api[_-]?key|authorization"
    r"|session[_-]?(?:id|token)|password)", re.I
)
PAIR_SECONDS = 300
CAPTURE_LIMITS = {"title": 200, "company": 200, "location": 120, "job_number": 120}
CAPTURE_REQUIRED = {"schema_version", "source_type", "source_url", "captured_at", "method", "jd_text"}


class BrowserError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def normalize_capture(draft):
    if (not isinstance(draft, dict) or not CAPTURE_REQUIRED <= draft.keys()
            or draft.keys() - (CAPTURE_REQUIRED | CAPTURE_LIMITS.keys() | {"edited"})
            or type(draft["schema_version"]) is not int or draft["schema_version"] != 1
            or draft["source_type"] != "browser_page" or draft["method"] not in ("dom", "selection")):
        raise BrowserError("请输入有效的浏览器 JD 草稿 v1。")
    result = dict(draft)
    for key, limit in {"source_url": 2048, "captured_at": 64, "jd_text": 15000, **CAPTURE_LIMITS}.items():
        if key not in draft:
            continue
        value = draft[key]
        if not isinstance(value, str) or not (30 if key == "jd_text" else 1) <= len(value.strip()) <= limit:
            raise BrowserError(f"草稿字段 {key} 内容为空或超出长度限制。")
        result[key] = value.strip()
    if "edited" in draft and type(draft["edited"]) is not bool:
        raise BrowserError("草稿的编辑标记必须是布尔值。")
    try:
        stamp = result["captured_at"]
        if "T" not in stamp or datetime.fromisoformat(stamp.replace("Z", "+00:00")).utcoffset() is None:
            raise ValueError
    except ValueError as error:
        raise BrowserError("采集时间必须包含日期、时间和时区。") from error
    source = result["source_url"]
    try:
        parsed = urlsplit(source)
        host = (parsed.hostname or "").rstrip(".")
        if (not source.startswith(("http://", "https://")) or not host or any(c in source for c in '\\<>"`')
                or any(char.isspace() or ord(char) < 32 for char in source)
                or parsed.username is not None or parsed.password is not None
                or parsed.port == 0 or host.endswith((".localhost", ".local"))):
            raise ValueError
        try:
            address = ip_address(host)
        except ValueError:
            if ("." not in host or not host.rsplit(".", 1)[-1][:1].isalpha()
                    or not re.fullmatch(r"[\w.-]+", host)):
                raise ValueError
        else:
            if not address.is_global or address.is_multicast:
                raise ValueError
        parts = [parsed.query, parsed.fragment.rsplit("?", 1)[-1]]
        if any(URL_SECRET.fullmatch(key) for query in parts for key, _ in parse_qsl(query, keep_blank_values=True)):
            raise ValueError
    except ValueError as error:
        raise BrowserError("来源必须是无账号、令牌或本机地址的公开 HTTP(S) 岗位链接。") from error
    return result


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


class BrowserAccess:
    def __init__(self, path, extension_ids):
        self.path = path
        self.ids = frozenset(extension_ids)
        if not self.ids or any(not EXTENSION_ID.fullmatch(value) for value in self.ids):
            raise ValueError("需指定 32 位的 Chrome 或 Edge 扩展 ID。")
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS pairing (
                    owner TEXT PRIMARY KEY, code TEXT, expires REAL, token TEXT
                );
                CREATE TABLE IF NOT EXISTS browser_token (
                    owner TEXT NOT NULL, token TEXT NOT NULL,
                    PRIMARY KEY (owner, token)
                );
                CREATE TABLE IF NOT EXISTS browser_task (
                    owner TEXT NOT NULL, request_key TEXT NOT NULL,
                    payload_hash TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE,
                    PRIMARY KEY (owner, request_key)
                );
                CREATE TABLE IF NOT EXISTS browser_resume (
                    owner TEXT NOT NULL, task_id TEXT NOT NULL, PRIMARY KEY (owner, task_id)
                );
            """)
            conn.execute("INSERT OR IGNORE INTO browser_token SELECT owner, token FROM pairing WHERE token IS NOT NULL")
            conn.execute("UPDATE pairing SET token=NULL WHERE token IS NOT NULL")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            yield conn

    def owner(self, origin):
        _, _, candidate = (origin or "").partition("chrome-extension://")
        if candidate not in self.ids or origin != f"chrome-extension://{candidate}":
            raise BrowserError("该扩展来源未获本机工作台授权。", 403)
        return candidate

    def issue(self, owner):
        code = token_urlsafe(18)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO pairing(owner, code, expires) VALUES (?, ?, ?) "
                "ON CONFLICT(owner) DO UPDATE SET code=excluded.code, expires=excluded.expires",
                (owner, digest(code), time.time() + PAIR_SECONDS),
            )
        return {"code": code, "expires_in": PAIR_SECONDS}

    def pair(self, owner, code):
        if not isinstance(code, str) or not SECRET.fullmatch(code):
            raise BrowserError("配对码无效或过期。", 401)
        token = token_urlsafe(32)
        with self.connect() as conn:
            updated = conn.execute(
                "UPDATE pairing SET code=NULL, expires=NULL WHERE owner=? AND code=? AND expires>?",
                (owner, digest(code), time.time()),
            )
            if updated.rowcount != 1:
                raise BrowserError("配对码无效或过期。", 401)
            conn.execute("INSERT INTO browser_token VALUES (?, ?)", (owner, digest(token)))
        return {"token": token}

    def authenticate(self, owner, authorization):
        prefix, _, token = (authorization or "").partition(" ")
        if prefix != "Bearer" or not SECRET.fullmatch(token):
            raise BrowserError("请先配对本机 Agent。", 401)
        with self.connect() as conn:
            row = conn.execute("SELECT 1 FROM browser_token WHERE owner=? AND token=?",
                               (owner, digest(token))).fetchone()
        if not row:
            raise BrowserError("配对令牌无效或已撤销。", 401)

    def revoke(self, owner):
        with self.connect() as conn:
            conn.execute("DELETE FROM pairing WHERE owner=?", (owner,))
            conn.execute("DELETE FROM browser_token WHERE owner=?", (owner,))
            conn.execute("DELETE FROM browser_resume WHERE owner=?", (owner,))

    @contextmanager
    def task_slot(self, owner, key, payload_hash, new_task_id):
        if not isinstance(key, str) or not IDEMPOTENCY_KEY.fullmatch(key):
            raise BrowserError("任务需提供有效的幂等键。")
        # Hold the writer lock while creating the immutable task snapshot.
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT task_id, payload_hash FROM browser_task WHERE owner=? AND request_key=?", (owner, key)
            ).fetchone()
            if row:
                if row[1] != payload_hash:
                    raise BrowserError("这个幂等键已用于不同的任务内容。", 409)
                task_id = row[0]
            else:
                conn.execute("INSERT INTO browser_task VALUES (?, ?, ?, ?)", (owner, key, payload_hash, new_task_id))
                task_id = new_task_id
            # Keep the binding even if the process stops before the snapshot is written.
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            yield task_id

    def task_ids(self, owner):
        with self.connect() as conn:
            return [row[0] for row in conn.execute(
                "SELECT task_id FROM browser_task WHERE owner=? ORDER BY task_id DESC LIMIT 100", (owner,)
            )]

    def require_task(self, owner, task_id):
        with self.connect() as conn:
            row = conn.execute("SELECT 1 FROM browser_task WHERE owner=? AND task_id=?", (owner, task_id)).fetchone()
        if not row:
            raise BrowserError("找不到该扩展的任务。", 404)

    def share_resume(self, owner, task_id, allowed):
        with self.connect() as conn:
            if allowed:
                conn.execute("INSERT OR IGNORE INTO browser_resume VALUES (?, ?)", (owner, task_id))
            else:
                conn.execute("DELETE FROM browser_resume WHERE owner=? AND task_id=?", (owner, task_id))

    def resume_ids(self, owner):
        with self.connect() as conn:
            return [row[0] for row in conn.execute(
                "SELECT task_id FROM browser_resume WHERE owner=? ORDER BY task_id DESC", (owner,)
            )]
