"""Read-only backends that serve skills to Deep Agents' ``SkillsMiddleware``.

Skills reach the agent through the same file tools it uses for the workspace. Three routes
of the ``CompositeBackend`` (see ``sparky.agent_runtime.build_backend``) are served here:

* ``/skills/built-in/`` and ``/skills/server/``: a folder on disk, through
  ``SourceSkillsBackend``, which hides the skills this user has switched off;
* ``/skills/user/``: ``UserSkillsBackend``, the user's ENABLED skills from the database.

Both are read-only at the backend: ``write``, ``edit``, ``delete`` and ``upload`` return an
error, whatever the permission rules say (they refuse writes under ``/skills/`` as well).

The agent is built once per chat, before anyone has typed, so the backends do not know a
user at construction. They ask for the user at call time (``user_id_getter``, by default the
turn's ``CURRENT_USER_ID`` ContextVar) and see nothing when there is none (scheduled runs).
The graph is only ever driven asynchronously, so only the ``a``-prefixed methods work; the
synchronous ones return an error result instead of touching the database.
"""

from __future__ import annotations

import base64
import logging
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

from deepagents.backends.protocol import (
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileData,
    FileDownloadResponse,
    FileInfo,
    FileUploadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.backends.utils import (
    InvalidGlobPatternError,
    _get_backend_read_file_type,
    _glob_search_files,
    file_data_to_string,
    grep_matches_from_files,
    slice_read_response,
)

from .spec import _is_image

logger = logging.getLogger(__name__)

READ_ONLY_ERROR = "Error: skills are read-only; change them in Settings"
SYNC_ERROR = "Error: skills can only be read asynchronously"

UserIdGetter = Callable[[], Optional[str]]
NamesGetter = Callable[[], Awaitable[Set[str]]]


# Set for the duration of a SCHEDULED run owned by a user: ``(user_id, True)``. Such a run has no
# ``CURRENT_USER_ID`` (nothing about the person is read or learned), but it may use the user's
# skills marked "allow in scheduled tasks", so the skills backends need to know whose they are.
SKILLS_SCOPE: ContextVar[Optional[Tuple[str, bool]]] = ContextVar("sparky_skills_scope", default=None)


def current_user_id() -> Optional[str]:
    """The user whose skills the running turn may use: the turn's user, or the owner of a
    scheduled run; None outside a turn and in other autonomous runs."""
    scope = SKILLS_SCOPE.get()
    if scope:
        return scope[0]
    from knowledge_graph.recall import CURRENT_USER_ID

    return CURRENT_USER_ID.get()


def current_unattended() -> bool:
    """True in a scheduled run: only the user's skills marked ``allow_unattended`` apply."""
    scope = SKILLS_SCOPE.get()
    return bool(scope and scope[1])


class _ReadOnlyBackend(BackendProtocol):
    """Refuses every write, and the synchronous read methods (see the module docstring)."""

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=READ_ONLY_ERROR)

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=READ_ONLY_ERROR)

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:
        return EditResult(error=READ_ONLY_ERROR)

    async def aedit(
        self, file_path: str, old_string: str, new_string: str, replace_all: bool = False
    ) -> EditResult:
        return EditResult(error=READ_ONLY_ERROR)

    def delete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error=READ_ONLY_ERROR)

    async def adelete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error=READ_ONLY_ERROR)

    def upload_files(self, files: List[tuple]) -> List[FileUploadResponse]:
        return [FileUploadResponse(path=p, error="permission_denied") for p, _ in files]

    async def aupload_files(self, files: List[tuple]) -> List[FileUploadResponse]:
        return self.upload_files(files)

    # The synchronous read side is not available (it would need a database round trip
    # from a thread that is not the event loop's).
    def ls(self, path: str) -> LsResult:
        return LsResult(error=SYNC_ERROR)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return ReadResult(error=SYNC_ERROR)

    def grep(self, pattern: str, path: Optional[str] = None, glob: Optional[str] = None, **kw: Any) -> GrepResult:
        return GrepResult(error=SYNC_ERROR)

    def glob(self, pattern: str, path: Optional[str] = None) -> GlobResult:
        return GlobResult(error=SYNC_ERROR)

    def download_files(self, paths: List[str]) -> List[FileDownloadResponse]:
        return [FileDownloadResponse(path=p, content=None, error="permission_denied") for p in paths]


def _skill_of(path: str) -> str:
    """The skill folder a backend-relative path belongs to (``/pdf/SKILL.md`` -> ``pdf``)."""
    parts = [p for p in (path or "").split("/") if p]
    return parts[0] if parts else ""


class SourceSkillsBackend(_ReadOnlyBackend):
    """A skills folder on disk (``inner``, a ``FilesystemBackend`` rooted at it), read-only,
    without the skills ``hidden`` names for the current user."""

    def __init__(self, inner: BackendProtocol, hidden: Optional[NamesGetter] = None) -> None:
        self._inner = inner
        self._hidden = hidden

    async def _hidden_names(self) -> Set[str]:
        return await self._hidden() if self._hidden else set()

    async def als(self, path: str) -> LsResult:
        hidden = await self._hidden_names()
        result = await self._inner.als(path)
        if result.error and _skill_of(path) == "" and "path_not_found" in result.error:
            return LsResult(entries=[])  # the folder does not exist (yet): no skills, no warning
        if result.error or not result.entries:
            return result
        # At the source root every entry is a skill folder; below it, a hidden skill has
        # no listing at all.
        if _skill_of(path) in hidden:
            return LsResult(entries=[])
        entries = [e for e in result.entries if _skill_of(e["path"]) not in hidden]
        return LsResult(entries=entries)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        if _skill_of(file_path) in await self._hidden_names():
            return ReadResult(error=f"File '{file_path}' not found")
        return await self._inner.aread(file_path, offset, limit)

    async def adownload_files(self, paths: List[str]) -> List[FileDownloadResponse]:
        hidden = await self._hidden_names()
        visible = [p for p in paths if _skill_of(p) not in hidden]
        got = {r.path: r for r in await self._inner.adownload_files(visible)} if visible else {}
        return [
            got.get(p) or FileDownloadResponse(path=p, content=None, error="file_not_found")
            for p in paths
        ]

    async def aglob(self, pattern: str, path: Optional[str] = None) -> GlobResult:
        hidden = await self._hidden_names()
        result = await self._inner.aglob(pattern, path)
        if result.error or not result.matches:
            return result
        result.matches = [m for m in result.matches if _skill_of(m["path"]) not in hidden]
        return result

    async def agrep(
        self, pattern: str, path: Optional[str] = None, glob: Optional[str] = None, **kw: Any
    ) -> GrepResult:
        hidden = await self._hidden_names()
        result = await self._inner.agrep(pattern, path, glob, **kw)
        if result.error or not result.matches:
            return result
        result.matches = [m for m in result.matches if _skill_of(m["path"]) not in hidden]
        return result


def _file_data(path: str, content: bytes, stamp: str) -> FileData:
    if _is_image(path):
        return {
            "content": base64.standard_b64encode(content).decode("ascii"),
            "encoding": "base64",
            "created_at": stamp,
            "modified_at": stamp,
        }
    return {
        "content": content.decode("utf-8", errors="replace"),
        "encoding": "utf-8",
        "created_at": stamp,
        "modified_at": stamp,
    }


class UserSkillsBackend(_ReadOnlyBackend):
    """The skills of ONE user, read-only, from the database.

    ``store`` is a ``SkillStore`` (or anything with ``load_enabled(user_id, unattended=)``).
    The user is ``user_id`` when given, else whoever ``user_id_getter`` names at call time;
    with no user nothing is visible. ``excluded`` names skills to leave out (a user skill
    may not replace a built-in one when an admin turned overrides off, or it is over the
    prompt budget). Only ENABLED skills are served.
    """

    def __init__(
        self,
        store: Any,
        user_id: Optional[str] = None,
        *,
        user_id_getter: UserIdGetter = current_user_id,
        unattended_getter: Callable[[], bool] = current_unattended,
        excluded: Optional[Callable[[str], Awaitable[Set[str]]]] = None,
    ) -> None:
        self._store = store
        self._user_id = user_id
        self._getter = user_id_getter
        self._unattended = unattended_getter
        self._excluded = excluded

    def _who(self) -> Optional[str]:
        return self._user_id or self._getter()

    async def _files(self) -> Dict[str, FileData]:
        """``{"/<skill>/<path>": FileData}`` of the current user's enabled skills."""
        user_id = self._who()
        if not user_id:
            return {}
        skills = await self._store.load_enabled(user_id, unattended=self._unattended())
        skip = await self._excluded(user_id) if self._excluded else set()
        files: Dict[str, FileData] = {}
        for name, entry in skills.items():
            if name in skip:
                continue
            updated = entry.get("updated_at")
            stamp = (
                updated.isoformat()
                if isinstance(updated, datetime)
                else datetime.now(timezone.utc).isoformat()
            )
            for path, content in entry["files"].items():
                files[f"/{name}/{path}"] = _file_data(path, content, stamp)
        return files

    async def als(self, path: str) -> LsResult:
        files = await self._files()
        base = path if path.endswith("/") else path + "/"
        infos: List[FileInfo] = []
        dirs: Set[str] = set()
        for key, fd in files.items():
            if not key.startswith(base):
                continue
            rest = key[len(base):]
            if "/" in rest:
                dirs.add(base + rest.split("/")[0] + "/")
                continue
            infos.append(
                {
                    "path": key,
                    "is_dir": False,
                    "size": len(file_data_to_string(fd).encode("utf-8")),
                    "modified_at": fd.get("modified_at", ""),
                }
            )
        infos.extend(FileInfo(path=d, is_dir=True, size=0, modified_at="") for d in sorted(dirs))
        infos.sort(key=lambda x: x["path"])
        return LsResult(entries=infos)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        fd = (await self._files()).get(file_path)
        if fd is None:
            return ReadResult(error=f"File '{file_path}' not found")
        if _get_backend_read_file_type(file_path) != "text":
            return ReadResult(file_data=fd)
        return slice_read_response(fd, offset, limit)

    async def adownload_files(self, paths: List[str]) -> List[FileDownloadResponse]:
        files = await self._files()
        out: List[FileDownloadResponse] = []
        for p in paths:
            fd = files.get(p)
            if fd is None:
                out.append(FileDownloadResponse(path=p, content=None, error="file_not_found"))
                continue
            raw = fd["content"]
            data = base64.standard_b64decode(raw) if fd["encoding"] == "base64" else raw.encode("utf-8")
            out.append(FileDownloadResponse(path=p, content=data, error=None))
        return out

    async def aglob(self, pattern: str, path: Optional[str] = None) -> GlobResult:
        files = await self._files()
        try:
            found = _glob_search_files(files, pattern, path)
        except InvalidGlobPatternError as exc:
            return GlobResult(error=str(exc))
        if found == "No files found":
            return GlobResult(matches=[])
        infos: List[FileInfo] = []
        for p in found.split("\n"):
            fd = files.get(p)
            infos.append(
                {
                    "path": p,
                    "is_dir": False,
                    "size": len(file_data_to_string(fd).encode("utf-8")) if fd else 0,
                    "modified_at": fd.get("modified_at", "") if fd else "",
                }
            )
        return GlobResult(matches=infos)

    async def agrep(
        self,
        pattern: str,
        path: Optional[str] = None,
        glob: Optional[str] = None,
        *,
        max_count: Optional[int] = None,
        **_kw: Any,
    ) -> GrepResult:
        files = await self._files()
        return grep_matches_from_files(files, pattern, path if path is not None else "/", glob, max_count=max_count)
