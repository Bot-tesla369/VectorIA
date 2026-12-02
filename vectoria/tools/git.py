"""Git local: un worktree por tarea (rama ``vectoria/task-<id>``), diff, commit y merge.

Nunca ``push``, ``remote`` ni ``fetch``. Los comandos git los lanza VectorIA (no el
agente) con un entorno mínimo y sin hooks.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..platform_utils import base_env

GIT_TIMEOUT = 60
MAX_DIFF_CHARS = 60_000


class GitError(RuntimeError):
    pass


def _env() -> dict[str, str]:
    env = base_env()
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"})
    return env


def git(cwd: str | Path, *args: str, check: bool = True, input_: str | None = None) -> str:
    cmd = ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false", *args]
    try:
        r = subprocess.run(cmd, cwd=str(cwd), env=_env(), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT, input=input_)
    except FileNotFoundError:
        raise GitError("git no está instalado.") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} tardó demasiado.") from None
    if check and r.returncode != 0:
        raise GitError((r.stderr or r.stdout).strip()[:500] or f"git {args[0]} falló")
    return r.stdout


def is_repo(path: str | Path) -> bool:
    try:
        return git(path, "rev-parse", "--is-inside-work-tree", check=True).strip() == "true"
    except GitError:
        return False


@dataclass
class MergeResult:
    ok: bool
    message: str
    conflicts: list[str]


class Worktrees:
    def __init__(self, project_path: str | Path):
        self.project = Path(project_path).resolve()
        if not is_repo(self.project):
            raise GitError("El proyecto no es un repositorio git. Ejecuta «git init» y haz un "
                           "primer commit para que los agentes puedan trabajar en worktrees.")
        try:
            git(self.project, "rev-parse", "--verify", "HEAD")
        except GitError:
            raise GitError("El repositorio no tiene ningún commit todavía; haz un primer "
                           "commit.") from None
        self._exclude_worktrees()

    def _exclude_worktrees(self) -> None:
        """Ignora ``.vectoria/`` vía ``.git/info/exclude`` (no toca tu .gitignore)."""
        git_dir = Path(git(self.project, "rev-parse", "--git-common-dir").strip())
        if not git_dir.is_absolute():
            git_dir = self.project / git_dir
        exclude = git_dir / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if ".vectoria/" not in text.splitlines():
            exclude.write_text(text + ("" if text.endswith("\n") or not text else "\n")
                               + "# VectorIA\n.vectoria/\n", encoding="utf-8")

    @staticmethod
    def branch(task_id: int) -> str:
        return f"vectoria/task-{task_id}"

    def path(self, task_id: int) -> Path:
        return paths.project_meta_dir(self.project) / "worktrees" / str(task_id)

    def create(self, task_id: int) -> Path:
        wt = self.path(task_id)
        if (wt / ".git").exists():
            return wt
        wt.parent.mkdir(parents=True, exist_ok=True)
        branch = self.branch(task_id)
        exists = git(self.project, "branch", "--list", branch).strip()
        if exists:
            git(self.project, "worktree", "add", str(wt), branch)
        else:
            git(self.project, "worktree", "add", "-b", branch, str(wt), "HEAD")
        return wt

    def commit_all(self, task_id: int, message: str) -> bool:
        """Confirma todos los cambios del worktree. Devuelve False si no había cambios."""
        wt = self.path(task_id)
        git(wt, "add", "-A")
        if not git(wt, "status", "--porcelain").strip():
            return False
        git(wt, "-c", "user.name=VectorIA", "-c", "user.email=vectoria@localhost",
            "commit", "-q", "-m", message)
        return True

    def base(self) -> str:
        return git(self.project, "rev-parse", "--abbrev-ref", "HEAD").strip()

    def diff(self, task_id: int) -> str:
        """Diff de la rama de la tarea respecto a la rama principal (lo que se integraría)."""
        out = git(self.project, "diff", "--no-color", f"{self.base()}...{self.branch(task_id)}",
                  check=False)
        if len(out) > MAX_DIFF_CHARS:
            out = out[:MAX_DIFF_CHARS] + "\n… (diff truncado)"
        return out

    def working_diff(self, task_id: int) -> str:
        """Cambios sin confirmar del worktree (para la herramienta git_diff del agente)."""
        wt = self.path(task_id)
        git(wt, "add", "-A", "--intent-to-add")
        out = git(wt, "diff", "--no-color", check=False)
        return out[:MAX_DIFF_CHARS]

    def status(self, task_id: int) -> str:
        return git(self.path(task_id), "status", "--short") or "(sin cambios)"

    def main_is_clean(self) -> bool:
        # Los archivos sin seguimiento no impiden el merge (git avisa si chocan).
        return not git(self.project, "status", "--porcelain", "--untracked-files=no").strip()

    def merge(self, task_id: int, title: str) -> MergeResult:
        branch = self.branch(task_id)
        if not self.main_is_clean():
            return MergeResult(False, "Tu rama principal tiene cambios sin confirmar; haz commit "
                                      "o guárdalos antes de integrar.", [])
        r = subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "user.name=VectorIA",
             "-c", "user.email=vectoria@localhost", "merge", "--no-ff", "--no-edit", "-m",
             f"VectorIA: integra tarea #{task_id} — {title}", branch],
            cwd=self.project, env=_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT)
        if r.returncode == 0:
            return MergeResult(True, "Integrada en " + self.base() + ".", [])
        conflicts = [ln for ln in git(self.project, "diff", "--name-only", "--diff-filter=U",
                                      check=False).splitlines() if ln]
        git(self.project, "merge", "--abort", check=False)
        return MergeResult(False, "Hay conflictos; no se ha integrado nada.", conflicts)

    def remove(self, task_id: int, delete_branch: bool = True) -> None:
        wt = self.path(task_id)
        if wt.exists():
            git(self.project, "worktree", "remove", "--force", str(wt), check=False)
        git(self.project, "worktree", "prune", check=False)
        if delete_branch:
            git(self.project, "branch", "-D", self.branch(task_id), check=False)
