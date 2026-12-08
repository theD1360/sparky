"""The Agent Skills format: parsing and validation, with no I/O and no database.

A skill is a folder with a ``SKILL.md`` (YAML frontmatter plus markdown) and optional
supporting files. This module turns the three ways a user can add one (an uploaded
``.zip`` / ``.skill`` archive, a single ``SKILL.md``, or the editor's fields) into one
validated ``SkillPackage`` that the API previews and stores.

A skill is untrusted third-party text. Nothing here writes to disk: an archive is read
in memory, member by member, with hard caps on the number of entries, on each member and
on the total bytes actually read (an archive's own size fields are never trusted).
Symbolic links, absolute paths, ``..`` segments, backslashes, drive letters and control
characters in a path refuse the whole import.

Limits (``SPARKY_SKILLS_MAX``, the cap on enabled skills, is read by
``sparky.skills.service``, not here):

* name: 1 to 64 characters of lowercase letters, digits and single hyphens, matching the
  folder name; description: 1 to 1,024 characters;
* at most ``MAX_FILES`` files and ``MAX_TOTAL_BYTES`` bytes per skill, ``MAX_FILE_BYTES``
  per file; ``SKILL.md`` at most ``MAX_SKILL_MD_BYTES``;
* text files (UTF-8, no NUL bytes) and common images only; other files are left out with
  a warning.
"""

from __future__ import annotations

import io
import posixpath
import re
import stat
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import yaml

SKILL_FILE = "SKILL.md"

MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_COMPATIBILITY = 500
MAX_FILES = 100
MAX_TOTAL_BYTES = 5 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024
MAX_SKILL_MD_BYTES = 256 * 1024
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
# Directory entries and ignored files count too: a zip of a million empty entries is a bomb.
MAX_ARCHIVE_ENTRIES = 1000
MAX_PATH_CHARS = 200

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_FRONTMATTER_RE = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_IGNORED_NAMES = {".DS_Store", "Thumbs.db"}
_IGNORED_DIRS = {"__MACOSX"}
_KNOWN_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


class SkillError(ValueError):
    """The skill cannot be imported or saved; the message is shown to the user."""


@dataclass
class SkillPackage:
    """A validated skill, ready to preview or store."""

    name: str
    description: str
    files: Dict[str, bytes]
    warnings: List[str] = field(default_factory=list)
    source: str = "upload"
    source_ref: str = ""
    # For an import from a URL: a URL that fetches exactly this version again (the commit pinned).
    pinned_url: str = ""

    @property
    def skill_md(self) -> str:
        return self.files[SKILL_FILE].decode("utf-8")

    @property
    def total_bytes(self) -> int:
        return sum(len(v) for v in self.files.values())

    def file_list(self) -> List[Dict[str, Any]]:
        return [{"path": p, "size": len(c)} for p, c in sorted(self.files.items())]


def validate_name(name: Any) -> str:
    """The skill name, or a ``SkillError`` saying what is wrong with it."""
    if not isinstance(name, str) or not name:
        raise SkillError("The skill needs a name")
    if len(name) > MAX_NAME:
        raise SkillError(f"The name is longer than {MAX_NAME} characters")
    if not NAME_RE.match(name):
        raise SkillError(
            "The name may only use lowercase letters, digits and single hyphens, "
            "and may not start or end with a hyphen"
        )
    return name


def validate_description(description: Any) -> str:
    if not isinstance(description, str) or not description.strip():
        raise SkillError("The skill needs a description")
    text = description.strip()
    if len(text) > MAX_DESCRIPTION:
        raise SkillError(f"The description is longer than {MAX_DESCRIPTION} characters")
    return text


def split_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """``(frontmatter, body)`` of a SKILL.md; ``SkillError`` when it has no valid frontmatter."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise SkillError("SKILL.md must start with a YAML frontmatter block between '---' lines")
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        raise SkillError("The SKILL.md frontmatter is not valid YAML") from None
    if not isinstance(data, dict):
        raise SkillError("The SKILL.md frontmatter must be a set of key: value pairs")
    return data, text[match.end():]


def parse_skill_md(text: str, *, folder: Optional[str] = None) -> Tuple[str, str, List[str]]:
    """``(name, description, warnings)`` of a SKILL.md, validated.

    ``folder`` is the directory the file sits in (when it came from an archive); the
    frontmatter name must match it.
    """
    data, _body = split_frontmatter(text)
    name = validate_name(data.get("name"))
    description = validate_description(data.get("description"))
    if folder is not None and folder != name:
        raise SkillError(f"The name '{name}' does not match the folder '{folder}'")
    warnings: List[str] = []
    compat = data.get("compatibility")
    if compat is not None and (not isinstance(compat, str) or len(compat) > MAX_COMPATIBILITY):
        raise SkillError(f"'compatibility' must be text of at most {MAX_COMPATIBILITY} characters")
    meta = data.get("metadata")
    if meta is not None and not isinstance(meta, dict):
        raise SkillError("'metadata' must be a set of key: value pairs")
    if isinstance(meta, dict) and "include_tools" in meta:
        warnings.append(
            "metadata.include_tools is ignored: a skill cannot add or reveal tools in Sparky"
        )
    if data.get("allowed-tools") is not None:
        warnings.append("allowed-tools is ignored: a skill cannot grant itself tools")
    unknown = sorted(str(k) for k in data if k not in _KNOWN_KEYS)
    if unknown:
        warnings.append("Unknown frontmatter keys are ignored: " + ", ".join(unknown))
    return name, description, warnings


def clean_path(raw: str) -> str:
    """A safe relative POSIX path, or ``SkillError`` for anything that could leave the folder."""
    if not isinstance(raw, str) or not raw:
        raise SkillError("A file has an empty path")
    if len(raw) > MAX_PATH_CHARS:
        raise SkillError("A file path is too long")
    if "\\" in raw or any(ord(c) < 32 for c in raw):
        raise SkillError(f"Unsafe file path: {raw!r}")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise SkillError(f"Absolute file paths are not allowed: {raw!r}")
    parts = raw.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SkillError(f"Unsafe file path: {raw!r}")
    return "/".join(parts)


def _is_text(content: bytes) -> bool:
    if b"\x00" in content:
        return False
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _is_image(path: str) -> bool:
    return path.lower().endswith(IMAGE_EXTENSIONS)


def finish_package(
    files: Dict[str, bytes],
    *,
    folder: Optional[str] = None,
    warnings: Optional[List[str]] = None,
    source: str = "upload",
    source_ref: str = "",
) -> SkillPackage:
    """Check a file set (path -> bytes) and make a ``SkillPackage`` of it.

    Applies the per-skill limits and drops files that are neither text nor images (with a
    warning). Used by every import path, so the limits are the same for all of them.
    """
    warnings = list(warnings or [])
    if SKILL_FILE not in files:
        raise SkillError("The skill has no SKILL.md")
    kept: Dict[str, bytes] = {}
    for raw_path, content in files.items():
        path = clean_path(raw_path)
        if len(content) > MAX_FILE_BYTES:
            raise SkillError(f"{path} is larger than {MAX_FILE_BYTES // 1024} KB")
        if path == SKILL_FILE:
            if len(content) > MAX_SKILL_MD_BYTES:
                raise SkillError(f"SKILL.md is larger than {MAX_SKILL_MD_BYTES // 1024} KB")
            if not _is_text(content):
                raise SkillError("SKILL.md must be UTF-8 text")
        elif not (_is_image(path) or _is_text(content)):
            warnings.append(f"Left out {path}: only text files and images are kept")
            continue
        kept[path] = content
    if len(kept) > MAX_FILES:
        raise SkillError(f"The skill has more than {MAX_FILES} files")
    total = sum(len(c) for c in kept.values())
    if total > MAX_TOTAL_BYTES:
        raise SkillError(f"The skill is larger than {MAX_TOTAL_BYTES // (1024 * 1024)} MB")
    name, description, fm_warnings = parse_skill_md(kept[SKILL_FILE].decode("utf-8"), folder=folder)
    return SkillPackage(
        name=name,
        description=description,
        files=kept,
        warnings=warnings + fm_warnings,
        source=source,
        source_ref=source_ref,
    )


def package_from_skill_md(content: bytes, *, source_ref: str = "") -> SkillPackage:
    """A skill from a single uploaded SKILL.md."""
    if len(content) > MAX_SKILL_MD_BYTES:
        raise SkillError(f"SKILL.md is larger than {MAX_SKILL_MD_BYTES // 1024} KB")
    if not _is_text(content):
        raise SkillError("SKILL.md must be UTF-8 text")
    return finish_package({SKILL_FILE: content}, source="upload", source_ref=source_ref)


def package_from_editor(
    name: str, description: str, body: str, *, files: Optional[Dict[str, str]] = None
) -> SkillPackage:
    """A skill written in the editor: the SKILL.md is built from the fields."""
    name = validate_name(name)
    description = validate_description(description)
    # yaml.safe_dump quotes whatever needs it, so a description with ':' or '#' round-trips.
    front = yaml.safe_dump(
        {"name": name, "description": description},
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=10_000,
    )
    text = f"---\n{front}---\n\n{(body or '').strip()}\n"
    all_files: Dict[str, bytes] = {SKILL_FILE: text.encode("utf-8")}
    for path, content in (files or {}).items():
        if path == SKILL_FILE:
            raise SkillError("SKILL.md is built from the name, description and body")
        all_files[clean_path(path)] = content.encode("utf-8")
    return finish_package(all_files, folder=None, source="editor")


class MultipleSkills(SkillError):
    """The archive holds several skill folders; ``candidates`` lists them (a folder path
    inside the archive, ``""`` for the archive root) so the caller can ask which one."""

    def __init__(self, candidates: List[str], total: Optional[int] = None) -> None:
        super().__init__("The archive contains more than one skill")
        self.candidates = candidates
        self.total = total if total is not None else len(candidates)  # more than listed when capped


def _check_member(info: zipfile.ZipInfo) -> None:
    mode = (info.external_attr >> 16) & 0xFFFF
    if stat.S_ISLNK(mode):
        raise SkillError(f"The archive contains a symbolic link: {info.filename!r}")
    if info.flag_bits & 0x1:
        raise SkillError("The archive is encrypted")


def _choose_folder(members: List[Tuple[str, zipfile.ZipInfo]], subdir: Optional[str]) -> str:
    """The skill folder (``""`` = the archive root) to import from a repository-style archive."""
    found = sorted(
        {p[: -len(SKILL_FILE)].rstrip("/") for p, _ in members if p == SKILL_FILE or p.endswith("/" + SKILL_FILE)}
    )
    wanted = (subdir or "").strip("/")
    if wanted:
        try:
            wanted = clean_path(wanted)
        except SkillError:
            raise SkillError("The path to the skill folder is not valid") from None
        under = [c for c in found if c == wanted or c.startswith(wanted + "/")]
        if not under:
            raise SkillError(f"There is no SKILL.md in {wanted}")
        if wanted in under:
            return wanted
        found = under
    if not found:
        raise SkillError("The archive has no SKILL.md")
    if len(found) > 1:
        raise MultipleSkills(found)
    return found[0]


def package_from_zip(
    data: bytes,
    *,
    source_ref: str = "",
    select: bool = False,
    strip_wrapper: bool = False,
    subdir: Optional[str] = None,
) -> SkillPackage:
    """A skill from a ``.zip`` / ``.skill`` archive: one skill folder, or SKILL.md at the root.

    Read entirely in memory. Refused: symlinks, unsafe paths, encrypted members, more
    than one skill, and anything over the size limits (counted on the bytes really read,
    so a forged size field does not help).

    ``select=True`` is for a whole repository's archive: the skill folder is picked from
    wherever it sits (``subdir``, or the only folder with a SKILL.md; ``MultipleSkills`` lists
    them when there are several), ``strip_wrapper`` drops the single top folder GitHub adds,
    and only the chosen folder is checked: other files, links and odd paths are ignored.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise SkillError(f"The file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise SkillError("This is not a valid zip archive") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise SkillError(f"The archive has more than {MAX_ARCHIVE_ENTRIES} entries")
        members: List[Tuple[str, zipfile.ZipInfo]] = []
        warnings: List[str] = []
        for info in infos:
            name = info.filename
            if not select:
                _check_member(info)
            if info.is_dir():
                if name.strip("/") and not select:
                    clean_path(name.rstrip("/"))
                continue
            parts = name.split("/")
            if parts[0] in _IGNORED_DIRS or parts[-1] in _IGNORED_NAMES:
                continue
            try:
                path = clean_path(name)
            except SkillError:
                if select:
                    continue  # an odd name outside the skill is not our concern
                raise
            members.append((path, info))
        if select:
            if strip_wrapper:
                tops = {p.split("/", 1)[0] for p, _ in members}
                if len(tops) == 1 and all("/" in p for p, _ in members):
                    members = [(p.split("/", 1)[1], i) for p, i in members]
            chosen = _choose_folder(members, subdir)
            if chosen:
                base = chosen.rsplit("/", 1)[-1]
                members = [
                    (f"{base}/{p[len(chosen) + 1:]}", i) for p, i in members if p.startswith(chosen + "/")
                ]
            for _p, info in members:
                _check_member(info)
        declared = 0
        for path, info in members:
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode & 0o111:
                warnings.append(
                    f"{path} is marked executable in the archive; Sparky stores no file modes"
                )
            declared += info.file_size
            if info.file_size > MAX_FILE_BYTES:
                raise SkillError(f"{path} is larger than {MAX_FILE_BYTES // 1024} KB")
            if declared > MAX_TOTAL_BYTES:
                raise SkillError(
                    f"The skill is larger than {MAX_TOTAL_BYTES // (1024 * 1024)} MB uncompressed"
                )
        if not members:
            raise SkillError("The archive has no files")
        if len(members) > MAX_FILES + 50:  # a little slack for files that are left out
            raise SkillError(f"The skill has more than {MAX_FILES} files")

        skill_mds = sorted(p for p, _ in members if p == SKILL_FILE or p.endswith("/" + SKILL_FILE))
        folder: Optional[str] = None
        prefix = ""
        if len(skill_mds) > 1 and SKILL_FILE in skill_mds:
            raise MultipleSkills([""] + [p[: -len(SKILL_FILE)].rstrip("/") for p in skill_mds if p != SKILL_FILE])
        if SKILL_FILE in skill_mds:
            pass  # SKILL.md at the root: the name comes from the frontmatter
        else:
            top = [p for p in skill_mds if p.count("/") == 1]
            if len(top) == 1 and len(skill_mds) == 1:
                prefix = top[0][: -len(SKILL_FILE)]
                folder = prefix.rstrip("/")
            elif len(skill_mds) > 1:
                raise MultipleSkills([p[: -len(SKILL_FILE)].rstrip("/") for p in skill_mds])
            else:
                raise SkillError("The archive has no SKILL.md at its top level or in a single folder")

        files: Dict[str, bytes] = {}
        total = 0
        for path, info in members:
            if prefix and not path.startswith(prefix):
                warnings.append(f"Left out {path}: it is outside the skill folder")
                continue
            rel = path[len(prefix):]
            try:
                with zf.open(info) as fh:
                    content = fh.read(MAX_FILE_BYTES + 1)
            except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
                raise SkillError(f"The archive is damaged or uses an unsupported format ({rel})") from None
            if len(content) > MAX_FILE_BYTES:
                raise SkillError(f"{rel} is larger than {MAX_FILE_BYTES // 1024} KB")
            total += len(content)
            if total > MAX_TOTAL_BYTES:
                raise SkillError(
                    f"The skill is larger than {MAX_TOTAL_BYTES // (1024 * 1024)} MB uncompressed"
                )
            files[rel] = content
    return finish_package(
        files, folder=folder, warnings=warnings, source="upload", source_ref=source_ref
    )


def package_from_upload(filename: str, data: bytes) -> SkillPackage:
    """A skill from an uploaded file, by its kind: ``.zip`` / ``.skill`` or ``.md``."""
    lower = (filename or "").lower()
    ref = posixpath.basename((filename or "").strip())[:200]
    if lower.endswith((".zip", ".skill")):
        return package_from_zip(data, source_ref=ref)
    if lower.endswith(".md"):
        return package_from_skill_md(data, source_ref=ref)
    raise SkillError("Upload a .zip or .skill archive, or a SKILL.md file")
