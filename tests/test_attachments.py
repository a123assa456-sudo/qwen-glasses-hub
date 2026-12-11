"""Tests for attachment discovery, prompt markers, snapshot diffs, and archiving."""

from __future__ import annotations

import os
import time
from pathlib import Path

from app.attachments import (
    append_artifact_instruction,
    collect_task_attachments,
    strip_attachment_markers,
    take_directory_snapshot,
)


def test_prompt_instruction_and_strip_markers() -> None:
    p = append_artifact_instruction("帮我做一张海报")
    assert "ATTACHMENT:" in p
    assert p.startswith("帮我做一张海报")

    raw = "已完成海报生成！\nATTACHMENT: E:/out/poster.png\n- ATTACHMENT: C:/tmp/spec.pdf\n请查收。"
    cleaned = strip_attachment_markers(raw)
    assert "ATTACHMENT" not in cleaned
    assert "已完成海报生成！" in cleaned
    assert "请查收。" in cleaned


def test_collect_explicit_and_snapshot_attachments(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "hub_data"
    monkeypatch.setenv("QWEN_HUB_DATA_DIR", str(data_dir))

    workdir = tmp_path / "workspace"
    workdir.mkdir()
    codex_home = tmp_path / "codex_home"
    gen_dir = codex_home / "generated_images"
    gen_dir.mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    # Pre-existing noise file in workdir & skill doc that shouldn't be picked up
    (workdir / "existing_notes.txt").write_text("old", encoding="utf-8")
    skill_dir = codex_home / "skills" / ".system" / "imagegen"
    skill_dir.mkdir(parents=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text("# skill", encoding="utf-8")

    started_at = time.time()
    before = take_directory_snapshot(str(workdir), ["codex"])

    # Simulate CLI creating:
    # 1. Explicit ATTACHMENT image in workdir
    poster = workdir / "huawei_vr.png"
    poster.write_bytes(b"\x89PNG\r\n\x1a\nfake_png_bytes_1")

    # 2. Markdown-linked PDF in workdir
    report = workdir / "vr_report.pdf"
    report.write_bytes(b"%PDF-1.4\nfake_pdf")

    # 3. Silent image saved inside $CODEX_HOME/generated_images/ (NOT mentioned in stdout!)
    silent_img = gen_dir / "silent_vr.webp"
    silent_img.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")

    # 4. Duplicate copy of poster with same content in workdir
    dup_poster = workdir / "huawei_vr_copy.png"
    dup_poster.write_bytes(b"\x89PNG\r\n\x1a\nfake_png_bytes_1")

    # Ensure mtime >= started_at
    now = time.time() + 0.5
    for f in (poster, report, silent_img, dup_poster):
        os.utime(f, (now, now))

    stdout_text = (
        f"已为你生成图片和报告，详情见 [报告](vr_report.pdf)。\n"
        f"ATTACHMENT: {poster}\n"
    )
    # Stderr mimics Codex printing SKILL.md path (must be ignored by strict_stderr!)
    stderr_text = f"Get-Content -LiteralPath '{skill_md}'\nreading existing_notes.txt\n"

    collected = collect_task_attachments(
        task_id="task_att_01",
        workdir=str(workdir),
        engine_ids=["codex"],
        before_snapshot=before,
        started_at=started_at,
        stdout_texts=[stdout_text],
        stderr_texts=[stderr_text],
    )

    filenames = [a["filename"] for a in collected]
    assert "huawei_vr.png" in filenames
    assert "vr_report.pdf" in filenames
    assert "silent_vr.webp" in filenames
    assert "SKILL.md" not in filenames
    assert "existing_notes.txt" not in filenames
    # Deduplicated by SHA256
    assert len(filenames) == 3

    kinds = {a["filename"]: a["kind"] for a in collected}
    assert kinds["huawei_vr.png"] == "image"
    assert kinds["silent_vr.webp"] == "image"
    assert kinds["vr_report.pdf"] == "file"
    for a in collected:
        assert Path(a["storage_path"]).is_file()


def test_agy_artifact_dirs_include_cli_and_ide_brain() -> None:
    from app.attachments import get_engine_artifact_dirs

    dirs = get_engine_artifact_dirs(["agy"])
    norm = {str(d).replace("\\", "/").lower() for d in dirs}
    assert any(p.endswith("/.gemini/antigravity/brain") for p in norm)
    assert any(p.endswith("/.gemini/antigravity-cli/brain") for p in norm)
