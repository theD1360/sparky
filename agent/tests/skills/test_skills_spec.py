"""Skill format validation and archive handling (no database, no disk)."""

from __future__ import annotations

import io
import stat
import zipfile

import pytest

from sparky.skills import spec
from sparky.skills.spec import SkillError

GOOD_MD = "---\nname: pdf-forms\ndescription: Fill in PDF forms. Use when asked to complete a form.\n---\n\n# Steps\nDo it.\n"


def make_zip(entries, *, symlink=(), executable=()):
    """``entries``: {path: bytes}. ``symlink``: paths stored as symlinks."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, data in entries.items():
            info = zipfile.ZipInfo(path)
            mode = stat.S_IFREG | 0o644
            if path in symlink:
                mode = stat.S_IFLNK | 0o777
            if path in executable:
                mode = stat.S_IFREG | 0o755
            info.external_attr = mode << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


def test_single_skill_md_parses():
    pkg = spec.package_from_upload("SKILL.md", GOOD_MD.encode())
    assert (pkg.name, pkg.source, pkg.source_ref) == ("pdf-forms", "upload", "SKILL.md")
    assert pkg.description.startswith("Fill in PDF forms")
    assert list(pkg.files) == ["SKILL.md"] and pkg.warnings == []


@pytest.mark.parametrize(
    "front,reason",
    [
        ("", "frontmatter"),
        ("---\nname: Bad_Name\ndescription: x\n---\n", "lowercase"),
        ("---\nname: -lead\ndescription: x\n---\n", "hyphen"),
        ("---\nname: a--b\ndescription: x\n---\n", "hyphen"),
        ("---\nname: " + "a" * 65 + "\ndescription: x\n---\n", "64"),
        ("---\nname: ok\n---\n", "description"),
        ("---\nname: ok\ndescription: " + "d" * 1025 + "\n---\n", "1024"),
        ("---\nname: [unclosed\n---\n", "YAML"),
        ("---\n- just\n- a list\n---\n", "key: value"),
        ("---\nname: ok\ndescription: x\nmetadata: nope\n---\n", "metadata"),
    ],
)
def test_invalid_frontmatter_is_refused(front, reason):
    with pytest.raises(SkillError) as exc:
        spec.package_from_skill_md((front + "body").encode())
    assert reason in str(exc.value)


def test_non_utf8_skill_md_is_refused():
    with pytest.raises(SkillError):
        spec.package_from_skill_md(b"---\nname: ok\n\xff\xfe\n")


def test_unknown_keys_and_tool_hints_warn_but_do_not_add_tools():
    md = (
        "---\nname: ok\ndescription: d\nmetadata:\n  include_tools: search_documents\n"
        "allowed-tools: Bash\nfoo: bar\n---\nbody"
    )
    pkg = spec.package_from_skill_md(md.encode())
    text = " ".join(pkg.warnings)
    assert "include_tools is ignored" in text and "allowed-tools is ignored" in text and "foo" in text


def test_editor_builds_a_round_tripping_skill_md():
    pkg = spec.package_from_editor("my-skill", "Does: things # with odd chars", "# Body\nText", files={"notes.md": "hi"})
    assert pkg.name == "my-skill" and pkg.source == "editor"
    assert pkg.description == "Does: things # with odd chars"
    assert pkg.skill_md.endswith("# Body\nText\n")
    assert set(pkg.files) == {"SKILL.md", "notes.md"}


def test_editor_rejects_bad_name_and_skill_md_override():
    with pytest.raises(SkillError):
        spec.package_from_editor("Bad Name", "d", "b")
    with pytest.raises(SkillError):
        spec.package_from_editor("ok", "d", "b", files={"SKILL.md": "x"})
    with pytest.raises(SkillError):
        spec.package_from_editor("ok", "d", "b", files={"../x": "x"})


def test_zip_with_one_folder():
    data = make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "pdf-forms/ref/guide.md": b"# guide", "__MACOSX/x": b"junk", "pdf-forms/.DS_Store": b"x"})
    pkg = spec.package_from_upload("pdf-forms.skill", data)
    assert pkg.name == "pdf-forms"
    assert sorted(pkg.files) == ["SKILL.md", "ref/guide.md"]
    assert pkg.source_ref == "pdf-forms.skill"


def test_zip_with_skill_md_at_the_root():
    pkg = spec.package_from_upload("x.zip", make_zip({"SKILL.md": GOOD_MD.encode(), "a.txt": b"a"}))
    assert pkg.name == "pdf-forms" and sorted(pkg.files) == ["SKILL.md", "a.txt"]


def test_zip_folder_name_must_match_the_skill_name():
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", make_zip({"other/SKILL.md": GOOD_MD.encode()}))
    assert "does not match the folder" in str(exc.value)


def test_zip_with_two_skills_is_refused():
    other = GOOD_MD.replace("pdf-forms", "other")
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "other/SKILL.md": other.encode()}))
    assert "more than one skill" in str(exc.value)


@pytest.mark.parametrize(
    "name",
    ["../evil.md", "pdf-forms/../../evil.md", "/etc/passwd", "pdf-forms/a\\b.md", "C:/x.md", "pdf-forms//x.md", "pdf-forms/\x01.md"],
)
def test_zip_paths_that_could_escape_are_refused(name):
    data = make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), name: b"x"})
    with pytest.raises(SkillError):
        spec.package_from_upload("x.zip", data)


def test_zip_symlink_is_refused():
    data = make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "pdf-forms/link": b"/etc/passwd"}, symlink={"pdf-forms/link"})
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", data)
    assert "symbolic link" in str(exc.value)


def test_zip_executable_bit_is_dropped_with_a_warning():
    data = make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "pdf-forms/run.sh": b"#!/bin/sh\n"}, executable={"pdf-forms/run.sh"})
    pkg = spec.package_from_upload("x.zip", data)
    assert any("executable" in w for w in pkg.warnings)
    assert "run.sh" in pkg.files  # stored as text, never as an executable


def test_zip_binary_files_are_left_out_with_a_warning():
    data = make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "pdf-forms/tool.bin": b"\x00\x01\x02", "pdf-forms/pic.png": b"\x89PNG\r\n"})
    pkg = spec.package_from_upload("x.zip", data)
    assert "tool.bin" not in pkg.files and "pic.png" in pkg.files
    assert any("tool.bin" in w for w in pkg.warnings)


def test_zip_file_too_large_is_refused():
    big = b"a" * (spec.MAX_FILE_BYTES + 1)
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "pdf-forms/big.txt": big}))
    assert "larger than" in str(exc.value)


def test_zip_bomb_is_capped_by_total_uncompressed_size():
    chunk = b"a" * (spec.MAX_FILE_BYTES - 10)
    entries = {"pdf-forms/SKILL.md": GOOD_MD.encode()}
    for i in range(7):  # 7 x ~1 MB compresses to a few KB, expands past the 5 MB cap
        entries[f"pdf-forms/f{i}.txt"] = chunk
    data = make_zip(entries)
    assert len(data) < 100_000
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", data)
    assert "MB" in str(exc.value)


def test_damaged_archive_member_is_a_clean_refusal():
    data = bytearray(make_zip({"pdf-forms/SKILL.md": GOOD_MD.encode(), "pdf-forms/a.txt": b"a" * 3000}))
    i = data.find(b"aaaa")  # inside a stored/deflated member: corrupt the compressed bytes
    data[len(data) // 3] ^= 0xFF
    with pytest.raises(SkillError):
        spec.package_from_upload("x.zip", bytes(data))


def test_too_many_files_is_refused():
    entries = {"pdf-forms/SKILL.md": GOOD_MD.encode()}
    for i in range(spec.MAX_FILES + 1):
        entries[f"pdf-forms/f{i}.txt"] = b"x"
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", make_zip(entries))
    assert "more than" in str(exc.value)


def test_too_many_archive_entries_is_refused():
    entries = {f"pdf-forms/d{i}/": b"" for i in range(spec.MAX_ARCHIVE_ENTRIES + 1)}
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", make_zip(entries))
    assert "entries" in str(exc.value)


def test_not_a_zip_and_unknown_extensions():
    with pytest.raises(SkillError):
        spec.package_from_upload("x.zip", b"not a zip")
    with pytest.raises(SkillError):
        spec.package_from_upload("x.exe", b"MZ")


def test_encrypted_zip_is_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("pdf-forms/SKILL.md", GOOD_MD)
    raw = bytearray(buf.getvalue())
    # set the "encrypted" general purpose bit in the local and central headers
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        i = raw.find(sig)
        off = 6 if sig == b"PK\x03\x04" else 8
        raw[i + off] |= 1
    with pytest.raises(SkillError) as exc:
        spec.package_from_upload("x.zip", bytes(raw))
    assert "encrypted" in str(exc.value)


def test_upload_size_cap():
    with pytest.raises(SkillError):
        spec.package_from_zip(b"0" * (spec.MAX_UPLOAD_BYTES + 1))
