"""Herramientas de archivos, git y comandos para un agente, siempre dentro de la jaula.

- Lectura: raíz = worktree de la tarea (o carpeta del proyecto en el chat 1:1).
- Escritura: solo en el worktree de la tarea.
- Comandos: solo en el sandbox. Fuera de la lista blanca, con red o la primera vez que se
  usa cada tipo de comando, se pide aprobación al usuario (la herramienta espera).
"""
from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from ..agents.base_prompt import wrap_untrusted
from ..security.pathjail import HIDDEN_DIRS, PROTECTED_DIRS, JailError, PathJail, is_protected
from ..security.policy import SHELL_META, command_allowed, command_kind
from .git import GitError, Worktrees, git
from .sandbox import Sandbox

log = logging.getLogger("vectoria.workspace")

MAX_READ_BYTES = 200 * 1024
MAX_WRITE_BYTES = 1024 * 1024
MAX_LIST = 500
MAX_MATCHES = 100
SKIP_DIRS = {*PROTECTED_DIRS, *HIDDEN_DIRS, "node_modules", "__pycache__", ".venv", "venv"}
PATCH_PATH_RE = re.compile(r"^(?:\+\+\+|---) (?:[ab]/)?(\S+)|^diff --git a/(\S+) b/(\S+)", re.M)

Handler = Callable[[dict[str, Any]], tuple[bool, str]]
AskFn = Callable[[str, str, dict[str, Any]], bool]     # (tipo, título, detalle) -> aprobado
AuditFn = Callable[[str, str, str], None]               # (acción, objetivo, resultado)

# Tipos de comando ya aprobados en esta sesión de la app, por proyecto.
_approved_kinds: dict[str, set[str]] = {}
_kinds_lock = threading.Lock()


def _is_text(data: bytes) -> bool:
    return b"\x00" not in data[:8192]


class Workspace:
    def __init__(self, read_root: Path | None, write_root: Path | None = None, *,
                 worktrees: Worktrees | None = None, task_id: int | None = None,
                 sandbox: Sandbox | None = None, allowed_commands: list[str] | None = None,
                 network_allowed: bool = False, ask: AskFn | None = None,
                 audit: AuditFn | None = None, project_key: str = "",
                 cancel: threading.Event | None = None):
        self.read_jail = PathJail(read_root) if read_root else None
        self.write_jail = PathJail(write_root) if write_root else None
        self.worktrees = worktrees
        self.task_id = task_id
        self.sandbox = sandbox
        self.allowed = list(allowed_commands or [])
        self.network_allowed = network_allowed
        self.ask = ask
        self.audit = audit or (lambda *_: None)
        self.project_key = project_key
        self.cancel = cancel

    # ------------------------------------------------------------------ util
    def _jail(self, write: bool) -> PathJail:
        jail = self.write_jail if write else self.read_jail
        if jail is None:
            raise JailError("No hay un proyecto abierto o esta herramienta solo funciona dentro "
                            "de una tarea con worktree.", "sin_raiz")
        return jail

    def _guard(self, fn: Callable[..., tuple[bool, str]], action: str) -> Handler:
        def handler(args: dict[str, Any]) -> tuple[bool, str]:
            try:
                return fn(**args)
            except JailError as e:
                self.audit(f"jail.block.{action}", str(args.get("path", ""))[:200], e.reason)
                return False, str(e)
            except GitError as e:
                return False, wrap_untrusted(f"git: {e}", "error de git")
            except OSError as e:
                return False, f"Error de archivos: {e.strerror or e}"
        return handler

    def handlers(self, tools: list[str]) -> dict[str, Handler]:
        table: dict[str, Handler] = {
            "read_file": self._guard(self.read_file, "read"),
            "list_dir": self._guard(self.list_dir, "list"),
            "search_text": self._guard(self.search_text, "search"),
            "write_file": self._guard(self.write_file, "write"),
            "apply_patch": self._guard(self.apply_patch, "patch"),
            "git_status": self._guard(self.git_status, "git"),
            "git_diff": self._guard(self.git_diff, "git"),
            "git_commit": self._guard(self.git_commit, "git"),
            "run_command": self._guard(self.run_command, "command"),
        }
        return {k: v for k, v in table.items() if k in tools}

    # --------------------------------------------------------------- lectura
    def read_file(self, path: str) -> tuple[bool, str]:
        jail = self._jail(False)
        p = jail.resolve(path, must_exist=True)
        if not p.is_file():
            return False, f"«{path}» no es un archivo."
        with p.open("rb") as fh:
            data = fh.read(MAX_READ_BYTES + 1)
        if not _is_text(data):
            return False, "Es un archivo binario."
        text = data[:MAX_READ_BYTES].decode("utf-8", "replace")
        note = "\n… (truncado a 200 KB)" if len(data) > MAX_READ_BYTES else ""
        return True, wrap_untrusted(text + note, f"archivo:{jail.rel(p)}")

    def list_dir(self, path: str = ".") -> tuple[bool, str]:
        jail = self._jail(False)
        p = jail.resolve(path, must_exist=True)
        if not p.is_dir():
            return False, f"«{path}» no es una carpeta."
        items = []
        for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
            if child.name in SKIP_DIRS or is_protected(Path(child.name)):
                continue
            items.append(child.name + ("/" if child.is_dir() else ""))
            if len(items) >= MAX_LIST:
                items.append("… (lista truncada)")
                break
        if not items:
            return True, "(carpeta vacía)"
        return True, wrap_untrusted("\n".join(items), f"carpeta:{jail.rel(p)}")

    def search_text(self, query: str, path: str = ".") -> tuple[bool, str]:
        jail = self._jail(False)
        base = jail.resolve(path, must_exist=True)
        q = query.lower()
        hits: list[str] = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not is_protected(Path(d))]
            for name in filenames:
                f = Path(dirpath) / name
                if is_protected(Path(name)) or f.is_symlink():
                    continue
                try:
                    if f.stat().st_size > MAX_WRITE_BYTES:
                        continue
                    data = f.read_bytes()
                except OSError:
                    continue
                if not _is_text(data):
                    continue
                for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                    if q in line.lower():
                        hits.append(f"{jail.rel(f)}:{n}: {line.strip()[:200]}")
                        if len(hits) >= MAX_MATCHES:
                            return True, wrap_untrusted("\n".join(hits) + "\n… (más resultados)",
                                                        "búsqueda")
        return True, wrap_untrusted("\n".join(hits), "búsqueda") if hits else "Sin resultados."

    # ------------------------------------------------------------- escritura
    def write_file(self, path: str, content: str) -> tuple[bool, str]:
        jail = self._jail(True)
        p = jail.resolve(path)
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            return False, "El contenido supera 1 MB."
        if p.exists() and p.is_dir():
            return False, f"«{path}» es una carpeta."
        p.parent.mkdir(parents=True, exist_ok=True)
        existed = p.exists()
        p.write_bytes(data)
        self.audit("fs.write", jail.rel(p), "ok")
        return True, f"{'Actualizado' if existed else 'Creado'} {jail.rel(p)} ({len(data)} bytes)."

    def apply_patch(self, patch: str) -> tuple[bool, str]:
        jail = self._jail(True)
        files: set[str] = set()
        for m in PATCH_PATH_RE.finditer(patch):
            for g in m.groups():
                if g and g != "/dev/null":
                    files.add(g)
        if not files:
            return False, "El parche no indica ningún archivo (usa formato diff unificado)."
        for f in files:
            jail.resolve(f)   # lanza JailError si sale de la jaula o toca algo protegido
        deleted = re.findall(r"^deleted file mode|^\+\+\+ /dev/null", patch, re.M)
        if deleted:
            if self.ask is None or not self.ask(
                    "delete", "Borrar archivos mediante un parche",
                    {"files": sorted(files), "patch": patch[:4000]}):
                self.audit("fs.delete", ", ".join(sorted(files))[:200], "denegado")
                return False, "El usuario no aprobó borrar archivos."
        if not patch.endswith("\n"):
            patch += "\n"
        try:
            git(jail.root, "apply", "--check", "--whitespace=nowarn", "-", input_=patch)
        except GitError as e:
            return False, "El parche no aplica:\n" + wrap_untrusted(str(e), "error de git")
        git(jail.root, "apply", "--whitespace=nowarn", "-", input_=patch)
        self.audit("fs.patch", ", ".join(sorted(files))[:200], "ok")
        return True, f"Parche aplicado en: {', '.join(sorted(files))}."

    # -------------------------------------------------------------------- git
    def _need_wt(self) -> Worktrees:
        if self.worktrees is None or self.task_id is None:
            raise GitError("git solo está disponible dentro de una tarea con worktree.")
        return self.worktrees

    def git_status(self) -> tuple[bool, str]:
        return True, wrap_untrusted(self._need_wt().status(self.task_id or 0), "git status")

    def git_diff(self) -> tuple[bool, str]:
        out = self._need_wt().working_diff(self.task_id or 0)
        return True, wrap_untrusted(out, "git diff") if out else "(sin cambios sin confirmar)"

    def git_commit(self, message: str) -> tuple[bool, str]:
        made = self._need_wt().commit_all(self.task_id or 0, message[:200])
        return True, "Commit creado." if made else "No había cambios que confirmar."

    # --------------------------------------------------------------- comandos
    def run_command(self, command: str, network: bool = False) -> tuple[bool, str]:
        command = command.strip()
        if self.sandbox is None:
            return False, "La ejecución de comandos no está disponible aquí."
        ok, msg = self.sandbox.status()
        if not ok:
            return False, msg + " (nunca se ejecutan comandos en el equipo del usuario)"
        workdir = self._jail(True).root
        if network and not self.network_allowed:
            return False, "No tienes permiso de red («permissions.network: false»)."
        kind = command_kind(command)
        listed = command_allowed(command, self.allowed)
        with _kinds_lock:
            known = kind in _approved_kinds.setdefault(self.project_key, set())
        reason = None
        if not listed:
            reason = ("contiene metacaracteres de shell" if SHELL_META.search(command)
                      else "no está en la lista blanca")
        elif network:
            reason = "pide acceso a red"
        elif not known:
            reason = f"es el primer uso de «{kind}»"
        if reason:
            approved = self.ask is not None and self.ask(
                "command", f"Ejecutar en el sandbox: {command[:80]}",
                {"command": command, "motivo": reason, "network": network})
            if not approved:
                self.audit("command.denied", command[:200], reason)
                return False, f"El usuario no aprobó el comando ({reason})."
            if listed:
                with _kinds_lock:
                    _approved_kinds[self.project_key].add(kind)
        try:
            res = self.sandbox.run(command, workdir, network=network, cancel=self.cancel)
        except RuntimeError as e:
            return False, str(e)
        self.audit("command.run", command[:200], f"exit {res.exit_code}")
        return res.exit_code == 0, wrap_untrusted(res.summary(), "salida del comando")


def reset_command_approvals() -> None:
    """Para tests."""
    with _kinds_lock:
        _approved_kinds.clear()
