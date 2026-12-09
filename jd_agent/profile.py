import json
import sqlite3
from contextlib import closing


def read_facts(path):
    if path.stat().st_size > 180_000:
        raise ValueError("事实档案过大，请拆分后导入。")
    facts = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(facts, list) or len(facts) > 300:
        raise ValueError("事实档案应包含最多 300 条事实的数组。")
    confirmed = {}
    for fact in facts:
        if not isinstance(fact, dict):
            raise ValueError("档案事实应当是对象。")
        if fact.get("confirmed") is not True:
            continue
        if any(not isinstance(fact.get(key), str) or not fact[key].strip() for key in ("id", "text", "source")):
            raise ValueError("已确认的事实必须含 id、text 和 source。")
        fact_id = fact["id"].strip()
        if fact_id in confirmed or len(fact["text"]) > 2000:
            raise ValueError("事实编号重复，或单条事实正文超过 2000 字。")
        confirmed[fact_id] = {"id": fact_id, "text": fact["text"].strip(), "source": fact["source"].strip()}
    return list(confirmed.values())


class Profile:
    def __init__(self, path):
        self.path = path

    def list_facts(self):
        if not self.path.is_file():
            return []
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute("SELECT id, text, source FROM fact ORDER BY id")
            return [dict(row) for row in rows]

    def import_facts(self, facts):
        if not facts:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("CREATE TABLE IF NOT EXISTS fact (id TEXT PRIMARY KEY NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL)")
            added = 0
            for fact in facts:
                key, text, source = fact["id"], fact["text"], fact["source"]
                existing = connection.execute("SELECT text, source FROM fact WHERE id = ?", (key,)).fetchone()
                if existing == (text, source):
                    continue
                if existing is not None:
                    raise ValueError(f"事实 {key} 已存在且内容有差异，此批次没有导入。请用新的事实编号记录修订。")
                connection.execute("INSERT INTO fact (id, text, source) VALUES (?, ?, ?)", (key, text, source))
                added += 1
        return added
