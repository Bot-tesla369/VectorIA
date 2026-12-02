"""Persistencia en SQLite (modo WAL) con migraciones versionadas.

Una sola conexión compartida y protegida por un ``RLock``: el volumen de
escrituras es bajo y así se evitan bloqueos entre hilos.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from . import paths
from .security.redact import redact
from .providers.registry import CLI_IDS

log = logging.getLogger("vectoria.store")

# Cada migración es un script SQL. Nunca se modifica una ya publicada: se añade otra.
MIGRATIONS: list[str] = [
    # 1 — esquema inicial
    """
    CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        path TEXT NOT NULL UNIQUE,
        sensitivity TEXT NOT NULL DEFAULT 'normal' CHECK (sensitivity IN ('normal','privado')),
        created_at REAL NOT NULL
    );
    CREATE TABLE conversations (
        id INTEGER PRIMARY KEY,
        project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        title TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE INDEX idx_conversations_project ON conversations(project_id, created_at);
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        author_type TEXT NOT NULL CHECK (author_type IN ('user','agent','system')),
        agent_id TEXT,
        content TEXT NOT NULL,
        created_at REAL NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_messages_conv ON messages(conversation_id, id);
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        parent_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        acceptance TEXT NOT NULL DEFAULT '',
        assignee_agent_id TEXT,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
            ('pending','in_progress','review','changes_requested','done','failed','cancelled')),
        depends_on_json TEXT NOT NULL DEFAULT '[]',
        worktree TEXT,
        result TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE INDEX idx_tasks_project_status ON tasks(project_id, status);
    CREATE INDEX idx_tasks_parent ON tasks(parent_id);
    CREATE TABLE tool_calls (
        id INTEGER PRIMARY KEY,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        agent_id TEXT,
        tool TEXT NOT NULL,
        args_json TEXT NOT NULL DEFAULT '{}',
        result_summary TEXT,
        status TEXT NOT NULL,
        duration_ms INTEGER,
        created_at REAL NOT NULL
    );
    CREATE INDEX idx_tool_calls_task ON tool_calls(task_id, id);
    CREATE TABLE approvals (
        id INTEGER PRIMARY KEY,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        agent_id TEXT,
        kind TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','denied')),
        created_at REAL NOT NULL,
        decided_at REAL
    );
    CREATE INDEX idx_approvals_status ON approvals(status);
    CREATE TABLE usage (
        id INTEGER PRIMARY KEY,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        agent_id TEXT,
        task_id INTEGER,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL,
        created_at REAL NOT NULL
    );
    CREATE INDEX idx_usage_created ON usage(created_at);
    CREATE INDEX idx_usage_agent ON usage(agent_id, created_at);
    CREATE INDEX idx_usage_provider ON usage(provider, created_at);
    CREATE TABLE events (
        id INTEGER PRIMARY KEY,
        type TEXT NOT NULL,
        agent_id TEXT,
        task_id INTEGER,
        payload_json TEXT NOT NULL DEFAULT '{}',
        ts REAL NOT NULL
    );
    CREATE INDEX idx_events_ts ON events(ts);
    CREATE INDEX idx_events_task ON events(task_id, ts);
    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        target TEXT,
        result TEXT,
        detail_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_audit_ts ON audit_log(ts);
    CREATE INDEX idx_audit_actor ON audit_log(actor, ts);
    -- La auditoría es de solo inserción: se impide modificar o borrar filas.
    CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'audit_log es de solo inserción'); END;
    CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'audit_log es de solo inserción'); END;
    """,
    # 2 — Fase 3: estados «proposed» (plan sin aprobar) y «approved» (listo para integrar),
    # plan, conversación, ciclos de revisión, notas y coste por tarea.
    """
    CREATE TABLE tasks_new (
        id INTEGER PRIMARY KEY,
        project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        parent_id INTEGER REFERENCES tasks_new(id) ON DELETE CASCADE,
        plan_id TEXT,
        conversation_id INTEGER,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        acceptance TEXT NOT NULL DEFAULT '',
        assignee_agent_id TEXT,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
            ('proposed','pending','in_progress','review','changes_requested','approved','done',
             'failed','cancelled')),
        depends_on_json TEXT NOT NULL DEFAULT '[]',
        worktree TEXT,
        result TEXT,
        review_cycles INTEGER NOT NULL DEFAULT 0,
        review_notes TEXT,
        cost_usd REAL NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    INSERT INTO tasks_new (id, project_id, parent_id, title, description, acceptance,
        assignee_agent_id, status, depends_on_json, worktree, result, created_at, updated_at)
        SELECT id, project_id, parent_id, title, description, acceptance, assignee_agent_id,
        status, depends_on_json, worktree, result, created_at, updated_at FROM tasks;
    DROP TABLE tasks;
    ALTER TABLE tasks_new RENAME TO tasks;
    CREATE INDEX idx_tasks_project_status ON tasks(project_id, status);
    CREATE INDEX idx_tasks_parent ON tasks(parent_id);
    CREATE INDEX idx_tasks_plan ON tasks(plan_id);
    """,
]


class StoreError(RuntimeError):
    pass


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else paths.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None,
                                    timeout=10)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA synchronous=NORMAL")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        try:
            self.migrate()
        except BaseException:
            self.conn.close()
            raise

    # ------------------------------------------------------------ migraciones
    def schema_version(self) -> int:
        with self._lock:
            self.conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = self.conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return int(row["v"] or 0)

    def migrate(self) -> None:
        current = self.schema_version()
        if current > len(MIGRATIONS):
            raise StoreError(
                f"La base de datos es de una versión más nueva ({current}) que la app "
                f"({len(MIGRATIONS)}). Actualiza VectorIA.")
        for version in range(current + 1, len(MIGRATIONS) + 1):
            log.info("Aplicando migración %d", version)
            script = MIGRATIONS[version - 1]
            with self._lock:
                # executescript hace COMMIT previo; envolvemos en una transacción explícita.
                self.conn.executescript(
                    "BEGIN;\n" + script +
                    f"\nINSERT INTO schema_version(version) VALUES ({version});\nCOMMIT;")

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # ---------------------------------------------------------------- helpers
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    # -------------------------------------------------------------- proyectos
    def add_project(self, name: str, path: str, sensitivity: str = "normal") -> int:
        resolved = str(Path(path).expanduser().resolve())
        with self._lock:
            row = self.conn.execute("SELECT id FROM projects WHERE path=?", (resolved,)).fetchone()
            if row:
                return int(row["id"])
            cur = self.conn.execute(
                "INSERT INTO projects(name, path, sensitivity, created_at) VALUES (?,?,?,?)",
                (name, resolved, sensitivity, time.time()))
            return int(cur.lastrowid)

    def get_project(self, project_id: int) -> sqlite3.Row | None:
        rows = self.query("SELECT * FROM projects WHERE id=?", (project_id,))
        return rows[0] if rows else None

    def project_sensitivity(self, path: str) -> str | None:
        """Sensibilidad guardada para una carpeta, o ``None`` si no está registrada."""
        resolved = str(Path(path).expanduser().resolve())
        rows = self.query("SELECT sensitivity FROM projects WHERE path=?", (resolved,))
        return rows[0]["sensitivity"] if rows else None

    def list_projects(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM projects ORDER BY name COLLATE NOCASE")

    # ---------------------------------------------------------- conversaciones
    def create_conversation(self, project_id: int | None, title: str = "") -> int:
        cur = self.execute("INSERT INTO conversations(project_id, title, created_at) VALUES (?,?,?)",
                           (project_id, title, time.time()))
        return int(cur.lastrowid)

    def add_message(self, conversation_id: int, author_type: str, content: str,
                    agent_id: str | None = None, meta: dict[str, Any] | None = None) -> int:
        cur = self.execute(
            "INSERT INTO messages(conversation_id, author_type, agent_id, content, created_at, meta_json)"
            " VALUES (?,?,?,?,?,?)",
            (conversation_id, author_type, agent_id, content, time.time(), _dumps(meta or {})))
        return int(cur.lastrowid)

    def list_messages(self, conversation_id: int) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM messages WHERE conversation_id=? ORDER BY id",
                          (conversation_id,))

    # ---------------------------------------------------------------- eventos
    def insert_event(self, ev: Any) -> None:
        self.execute("INSERT INTO events(type, agent_id, task_id, payload_json, ts) VALUES (?,?,?,?,?)",
                     (ev.type, ev.agent_id, ev.task_id, redact(_dumps(ev.payload)), ev.ts))

    # -------------------------------------------------------------- auditoría
    def audit(self, actor: str, action: str, target: str | None = None,
              result: str | None = None, detail: dict[str, Any] | None = None) -> int:
        """Añade una entrada a la auditoría (con los secretos redactados)."""
        cur = self.execute(
            "INSERT INTO audit_log(ts, actor, action, target, result, detail_json) VALUES (?,?,?,?,?,?)",
            (time.time(), actor, action, redact(target) if target else target, result,
             redact(_dumps(detail or {}))))
        return int(cur.lastrowid)

    def list_audit(self, limit: int = 500, actor: str | None = None) -> list[sqlite3.Row]:
        if actor:
            return self.query("SELECT * FROM audit_log WHERE actor=? ORDER BY id DESC LIMIT ?",
                              (actor, limit))
        return self.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))

    # ------------------------------------------------------------------- coste
    def record_usage(self, provider: str, model: str, input_tokens: int, output_tokens: int,
                     cost_usd: float | None, agent_id: str | None = None,
                     task_id: int | None = None) -> int:
        cur = self.execute(
            "INSERT INTO usage(provider, model, agent_id, task_id, input_tokens, output_tokens,"
            " cost_usd, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (provider, model, agent_id, task_id, input_tokens, output_tokens, cost_usd, time.time()))
        return int(cur.lastrowid)

    # El proveedor de prueba no factura: sus llamadas sin tarifa no son un hueco.
    API_USAGE = "provider NOT IN (" + ", ".join(repr(name) for name in CLI_IDS) + ")"
    _UNPRICED = f"cost_usd IS NULL AND provider != 'mock' AND {API_USAGE}"

    def _usage_since(self, select: str, since_ts: float, agent_id: str | None,
                     provider: str | None, extra: str = "1") -> float:
        sql = f"SELECT {select} AS v FROM usage WHERE created_at >= ? AND {extra}"
        params: list[Any] = [since_ts]
        if agent_id:
            sql += " AND agent_id = ?"
            params.append(agent_id)
        if provider:
            sql += " AND provider = ?"
            params.append(provider)
        return self.query(sql, params)[0]["v"]

    @staticmethod
    def midnight() -> float:
        lt = time.localtime()
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))

    def cost_since(self, since_ts: float, agent_id: str | None = None,
                   provider: str | None = None) -> float:
        """Suma de lo valorado. Ver ``unpriced_today`` para saber si es un mínimo."""
        return float(self._usage_since("COALESCE(SUM(cost_usd), 0)", since_ts, agent_id,
                                       provider, self.API_USAGE))

    def cost_today(self, **kw: Any) -> float:
        return self.cost_since(self.midnight(), **kw)

    def cli_usage_today(self) -> list[sqlite3.Row]:
        """Turnos CLI por proveedor, con métricas nativas y llamadas aisladas."""
        since = self.midnight()
        return self.query(
            "WITH cli AS ("
            "SELECT json_extract(meta_json, '$.provider') AS provider,"
            " json_extract(meta_json, '$.usage.input_tokens') AS i,"
            " json_extract(meta_json, '$.usage.output_tokens') AS o,"
            " json_extract(meta_json, '$.usage.cache_read_tokens') AS cached"
            " FROM messages WHERE created_at >= ? AND json_valid(meta_json)"
            " AND json_extract(meta_json, '$.terminal_bridge') = 1"
            " UNION ALL"
            " SELECT provider, input_tokens, output_tokens, NULL FROM usage"
            f" WHERE created_at >= ? AND NOT ({self.API_USAGE})"
            ") SELECT provider, SUM(i) AS i, SUM(o) AS o, SUM(cached) AS cached,"
            " COUNT(*) - COUNT(i) AS missing FROM cli GROUP BY provider ORDER BY provider",
            (since, since))

    def unpriced_today(self, agent_id: str | None = None, provider: str | None = None) -> int:
        """Llamadas de hoy sin tarifa, que ningún total ni presupuesto en USD incluye."""
        return int(self._usage_since("COUNT(*)", self.midnight(), agent_id, provider,
                                     self._UNPRICED))

    def task_unpriced(self, task_id: int) -> int:
        return int(self.query(f"SELECT COUNT(*) AS n FROM usage WHERE task_id=? AND "
                              f"{self._UNPRICED}", (task_id,))[0]["n"])

    def task_cost(self, task_id: int) -> float:
        return float(self.query("SELECT COALESCE(SUM(cost_usd),0) AS c FROM usage WHERE task_id=?",
                                (task_id,))[0]["c"])

    def pending_approvals_count(self) -> int:
        return int(self.query("SELECT COUNT(*) AS n FROM approvals WHERE status='pending'")[0]["n"])
