"""Central task orchestration: dispatch, multi-CLI execution, live SSE events, and notifications."""

from __future__ import annotations

import asyncio
import random
import re
import time
import uuid
from pathlib import Path
from typing import Any

from app.attachments import (
    append_artifact_instruction,
    archive_file_for_task,
    collect_task_attachments,
    decode_base64_payload,
    save_uploaded_bytes_for_task,
    strip_attachment_markers,
    take_directory_snapshot,
)
from app.cli_detector import DetectionResult, detect_all_engines
from app.config import ConfigManager
from app.database import Database
from app.executors.base import ExecutionResult
from app.executors.presets import build_execution_spec
from app.executors.runner import run_execution
from app.notifiers.base import NotificationMessage
from app.notifiers.manager import NotificationManager
from app.router import route_instruction


class EventBus:
    """In-memory pub/sub for SSE real-time UI updates."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        payload = {"type": event_type, "data": data, "ts": time.time()}
        for q in list(self._subscribers):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                pass


REAL_GLASSES_SOURCES = {"glasses_http", "glasses_mcp", "glasses_openai"}

_CN_DIGIT_MAP = str.maketrans({
    "零": "0", "〇": "0",
    "一": "1", "壹": "1", "幺": "1",
    "二": "2", "两": "2", "贰": "2",
    "三": "3", "叁": "3",
    "四": "4", "肆": "4",
    "五": "5", "伍": "5",
    "六": "6", "陆": "6",
    "七": "7", "柒": "7",
    "八": "8", "捌": "8",
    "九": "9", "玖": "9",
})


def normalize_voice_text(text: str) -> str:
    """Normalize Chinese spoken digits and strip punctuation/spaces for voice test matching."""
    converted = (text or "").translate(_CN_DIGIT_MAP)
    return re.sub(r"[\s，。！？、,.!?;:：\"'“”‘’\-]+", "", converted).lower()


class TaskManager:
    """Coordinates engine detection, routing, CLI execution, and notification delivery."""

    def __init__(
        self,
        config: ConfigManager,
        db: Database,
        notifier_manager: NotificationManager,
    ) -> None:
        self.config = config
        self.db = db
        self.notifier_manager = notifier_manager
        self.bus = EventBus()
        self._detections: dict[str, DetectionResult] = {}
        self._running_cancels: dict[str, asyncio.Event] = {}
        self._running_futures: dict[str, asyncio.Task[None]] = {}
        self._detect_lock = asyncio.Lock()
        self._conn_test: dict[str, Any] = {
            "status": "idle",  # idle | listening | passed | timeout
            "code": "",
            "phrase": "",
            "started_at": 0.0,
            "expires_at": 0.0,
            "received_text": "",
            "received_source": "",
            "passed_at": 0.0,
        }

    def start_connection_test(self, timeout_seconds: int = 120) -> dict[str, Any]:
        """Begin listening for a spoken verification phrase from the glasses."""
        code = "".join(str(random.randint(1, 9)) for _ in range(3))
        now = time.time()
        wake_name = str(self.config.get().get("glasses", {}).get("wake_name", "") or "电脑助手").strip() or "电脑助手"
        phrase = f"{wake_name}，测试连接 {code}"
        self._conn_test = {
            "status": "listening",
            "code": code,
            "phrase": phrase,
            "started_at": now,
            "expires_at": now + max(30, timeout_seconds),
            "received_text": "",
            "received_source": "",
            "passed_at": 0.0,
        }
        self.bus.publish("glasses_test_started", {"phrase": phrase, "code": code})
        return self.get_connection_test_status()

    def cancel_connection_test(self) -> dict[str, Any]:
        self._conn_test["status"] = "idle"
        return self.get_connection_test_status()

    def get_connection_test_status(self) -> dict[str, Any]:
        st = dict(self._conn_test)
        now = time.time()
        if st["status"] == "listening" and st["expires_at"] and now > st["expires_at"]:
            st["status"] = "timeout"
            self._conn_test["status"] = "timeout"
        remaining = max(0, int(st["expires_at"] - now)) if st["status"] == "listening" else 0
        return {
            **st,
            "remaining_seconds": remaining,
            "glasses": self.config.get().get("glasses", {}),
        }

    def reset_glasses_connection(self) -> dict[str, Any]:
        updated = self.config.update(
            {
                "glasses": {
                    "connected": False,
                    "last_connected_at": 0.0,
                    "last_source": "",
                    "last_phrase": "",
                }
            }
        )
        self._conn_test["status"] = "idle"
        self.bus.publish("glasses_status_changed", {"connected": False})
        return updated["glasses"]

    def _mark_glasses_connected(self, source: str, phrase: str) -> None:
        self.config.update(
            {
                "glasses": {
                    "connected": True,
                    "last_connected_at": time.time(),
                    "last_source": source,
                    "last_phrase": phrase[:120],
                }
            }
        )
        self.bus.publish("glasses_status_changed", {"connected": True, "source": source})

    def _matches_connection_test(self, text: str) -> bool:
        st = self._conn_test
        if st["status"] != "listening":
            return False
        if time.time() > float(st.get("expires_at", 0)):
            st["status"] = "timeout"
            return False
        norm = normalize_voice_text(text)
        code = str(st.get("code", ""))
        if code and code in norm:
            return True
        if "测试连接" in norm or "连接测试" in norm:
            return True
        return False

    def _is_unsolicited_connection_test(self, text: str) -> bool:
        norm = normalize_voice_text(text)
        return bool("测试连接" in norm or "连接测试" in norm)

    def get_detections(self) -> dict[str, DetectionResult]:
        return dict(self._detections)

    def refresh_detections_sync(self) -> dict[str, DetectionResult]:
        """Scan local CLI installations and enforce strict uninstallation disabling."""
        cfg = self.config.get()
        engines = cfg.get("engines", [])
        results = detect_all_engines(engines)
        self._detections = results

        changed = False
        updated_engines = []
        for e in engines:
            det = results.get(e["id"])
            if e.get("enabled") and (not det or not det.installed):
                e = dict(e)
                e["enabled"] = False
                changed = True
            updated_engines.append(e)
        if changed:
            self.config.update({"engines": updated_engines})
        return results

    async def refresh_detections(self) -> dict[str, DetectionResult]:
        async with self._detect_lock:
            res = await asyncio.to_thread(self.refresh_detections_sync)
            self.bus.publish("engines_updated", {"count": len(res)})
            return res

    def _format_ack(self, instruction: str, engine_names: list[str]) -> str:
        tpl = str(self.config.get().get("server", {}).get("ack_template", "")).strip()
        if not tpl:
            tpl = "已收到任务：{instruction_short}，正在调用 {engines} 处理，完成后将通过通知回传结果。"
        short = instruction.strip().replace("\n", " ")
        if len(short) > 40:
            short = short[:40] + "..."
        engines_str = "、".join(engine_names) if engine_names else "本地引擎"
        return tpl.replace("{instruction_short}", short).replace("{engines}", engines_str)

    async def submit_task(
        self,
        instruction: str,
        source: str = "glasses_http",
        keyword: str = "",
        workdir: str = "",
        engine_ids: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        wait_seconds: float = 0.0,
        allow_test_match: bool = False,
        input_attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Validate, route, persist, and asynchronously run a glasses instruction."""
        text = (instruction or "").strip()
        if not text and input_attachments:
            text = "请处理附带的图片/文件"
        if not text:
            return {
                "accepted": False,
                "task_id": "",
                "status": "rejected",
                "reply": "未收到有效指令内容，请说出或输入具体任务。",
            }

        is_real_glasses = source in REAL_GLASSES_SOURCES
        probe = f"{keyword} {text}".strip()
        matched_active_test = (is_real_glasses or allow_test_match) and self._matches_connection_test(probe)
        matched_unsolicited_test = is_real_glasses and self._is_unsolicited_connection_test(probe)
        if matched_active_test or matched_unsolicited_test:
            if matched_active_test or self._conn_test.get("status") == "listening":
                self._conn_test.update(
                    {
                        "status": "passed",
                        "received_text": text,
                        "received_source": source,
                        "passed_at": time.time(),
                    }
                )
            self._mark_glasses_connected(source, text)
            test_tid = f"test_{uuid.uuid4().hex[:10]}"
            ack = "连接测试成功！你的千问眼镜已经和电脑成功接通。"
            self.db.create_task(
                task_id=test_tid,
                source="glasses_test",
                raw_instruction=text,
                rendered_prompt=text,
                workdir="",
                status="succeeded",
                ack_text=ack,
                matched_rule_name="连接测试",
                matched_keyword=self._conn_test.get("code", ""),
                metadata={"test_source": source},
            )
            self.db.update_task(
                test_tid,
                status="succeeded",
                summary_text="✅ 眼镜与电脑已成功连通，可以开始正常使用啦。",
                started_at=time.time(),
                finished_at=time.time(),
            )
            self.bus.publish("task_created", {"task_id": test_tid, "status": "succeeded"})
            self.bus.publish("task_finished", {"task_id": test_tid, "status": "succeeded"})
            self.bus.publish(
                "glasses_test_passed",
                {"task_id": test_tid, "received_text": text, "source": source},
            )
            return {
                "accepted": True,
                "completed": True,
                "test_passed": True,
                "task_id": test_tid,
                "status": "succeeded",
                "reply": ack,
                "ack_text": ack,
            }

        if is_real_glasses:
            self._mark_glasses_connected(source, text)

        if not self._detections:
            await self.refresh_detections()

        cfg = self.config.get()
        decision = route_instruction(
            instruction=text,
            cfg=cfg,
            detections=self._detections,
            explicit_keyword=keyword,
            explicit_workdir=workdir,
            explicit_engine_ids=engine_ids,
        )

        if decision.blocked:
            return {
                "accepted": False,
                "task_id": "",
                "status": "blocked",
                "reply": decision.block_reason,
            }

        if not decision.selected_engines:
            return {
                "accepted": False,
                "task_id": "",
                "status": "no_engine",
                "reply": "当前没有已安装且勾选的 CLI 处理引擎，请在电脑端软件勾选至少一个已安装的引擎。",
            }

        task_id = f"task_{uuid.uuid4().hex[:12]}"
        engine_names = [e["name"] for e in decision.selected_engines]
        ack_text = self._format_ack(text, engine_names)

        self.db.create_task(
            task_id=task_id,
            source=source,
            raw_instruction=text,
            rendered_prompt=decision.rendered_prompt,
            workdir=decision.workdir,
            status="queued",
            ack_text=ack_text,
            matched_rule_id=decision.rule_id,
            matched_rule_name=decision.rule_name,
            matched_keyword=decision.matched_keyword,
            metadata=metadata,
        )

        archived_inputs: list[dict[str, Any]] = []
        for item in input_attachments or []:
            if not isinstance(item, dict):
                continue
            saved_item: dict[str, Any] | None = None
            file_path_str = str(item.get("file_path") or "").strip()
            data_b64 = str(item.get("data_base64") or "").strip()
            filename = str(item.get("filename") or "").strip()
            mime_type = str(item.get("mime_type") or "").strip()
            if file_path_str:
                saved_item = archive_file_for_task(
                    task_id,
                    Path(file_path_str),
                    direction="input",
                    display_name=filename,
                )
            elif data_b64 and filename:
                try:
                    raw_bytes = decode_base64_payload(data_b64)
                    saved_item = save_uploaded_bytes_for_task(
                        task_id,
                        filename,
                        raw_bytes,
                        mime_type=mime_type,
                        direction="input",
                    )
                except Exception:
                    saved_item = None
            if saved_item:
                db_att = self.db.add_task_attachment(
                    task_id=task_id,
                    attachment_id=saved_item["id"],
                    kind=saved_item["kind"],
                    filename=saved_item["filename"],
                    mime_type=saved_item["mime_type"],
                    size_bytes=saved_item["size_bytes"],
                    storage_path=saved_item["storage_path"],
                    original_path=saved_item["original_path"],
                    sha256=saved_item["sha256"],
                    direction="input",
                )
                archived_inputs.append(db_att)

        self.bus.publish("task_created", {"task_id": task_id, "status": "queued"})

        cancel_event = asyncio.Event()
        self._running_cancels[task_id] = cancel_event
        bg_task = asyncio.create_task(
            self._execute_task(
                task_id,
                decision.rendered_prompt,
                decision.workdir,
                decision.selected_engines,
                cancel_event,
                input_attachments=archived_inputs,
            )
        )
        self._running_futures[task_id] = bg_task

        if wait_seconds and wait_seconds > 0:
            try:
                await asyncio.wait_for(asyncio.shield(bg_task), timeout=min(wait_seconds, 120.0))
                completed = self.db.get_task(task_id) or {}
                return {
                    "accepted": True,
                    "completed": True,
                    "task_id": task_id,
                    "status": completed.get("status", "succeeded"),
                    "reply": completed.get("summary_text") or ack_text,
                    "ack_text": ack_text,
                    "engines": engine_names,
                    "matched_rule": decision.rule_name,
                    "attachments": completed.get("attachments", []),
                }
            except asyncio.TimeoutError:
                pass

        return {
            "accepted": True,
            "completed": False,
            "task_id": task_id,
            "status": "running",
            "reply": ack_text,
            "ack_text": ack_text,
            "engines": engine_names,
            "matched_rule": decision.rule_name,
        }

    async def _execute_task(
        self,
        task_id: str,
        prompt: str,
        workdir: str,
        engines: list[dict[str, Any]],
        cancel_event: asyncio.Event,
        input_attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        started_at = time.time()
        self.db.update_task(task_id, status="running", started_at=started_at)
        self.bus.publish("task_updated", {"task_id": task_id, "status": "running"})

        cfg = self.config.get()
        max_summary = int(cfg.get("notifiers", {}).get("policy", {}).get("max_summary_chars", 1500))
        multi_mode = str(cfg.get("routing", {}).get("multi_engine_mode", "parallel"))
        detections = self.get_detections()
        engine_ids = [str(e.get("id", "")) for e in engines]
        before_snapshot = await asyncio.to_thread(take_directory_snapshot, workdir, engine_ids)

        exec_prompt = prompt
        if input_attachments:
            input_lines = [
                f"- {att.get('filename', 'file')}: {att.get('storage_path', '')}"
                for att in input_attachments
                if att.get("storage_path")
            ]
            if input_lines:
                exec_prompt = "[用户附带本地文件]\n" + "\n".join(input_lines) + "\n\n" + exec_prompt
        exec_prompt = append_artifact_instruction(exec_prompt)

        async def _run_one(engine: dict[str, Any]) -> ExecutionResult:
            eid = engine["id"]
            ename = engine["name"]
            run_id = self.db.create_task_run(task_id, eid, ename, status="running")
            self.bus.publish("run_started", {"task_id": task_id, "run_id": run_id, "engine_id": eid, "engine_name": ename})

            det = detections.get(eid)
            if not det or not det.installed or not det.resolved_path:
                msg = f"引擎 {ename} 未安装或路径失效"
                self.db.update_task_run(
                    run_id,
                    status="failed",
                    exit_code=-1,
                    stderr_text=msg,
                    summary_text=msg,
                    duration_ms=0,
                    finished_at=time.time(),
                )
                return ExecutionResult(eid, ename, "failed", -1, "", msg, msg, 0)

            spec = build_execution_spec(engine, det.resolved_path, exec_prompt, workdir)

            async def _on_line(stream_name: str, line: str) -> None:
                self.bus.publish(
                    "run_log",
                    {
                        "task_id": task_id,
                        "run_id": run_id,
                        "engine_id": eid,
                        "stream": stream_name,
                        "line": line,
                    },
                )

            result = await run_execution(
                spec,
                on_line=_on_line,
                cancel_event=cancel_event,
                max_summary_chars=max_summary,
            )
            self.db.update_task_run(
                run_id,
                status=result.status,
                exit_code=result.exit_code,
                stdout_text=result.stdout_text,
                stderr_text=result.stderr_text,
                summary_text=result.summary_text,
                duration_ms=result.duration_ms,
                finished_at=time.time(),
            )
            self.bus.publish(
                "run_finished",
                {
                    "task_id": task_id,
                    "run_id": run_id,
                    "engine_id": eid,
                    "status": result.status,
                    "duration_ms": result.duration_ms,
                },
            )
            return result

        try:
            results: list[ExecutionResult] = []
            if multi_mode == "sequential":
                for eng in engines:
                    if cancel_event.is_set():
                        break
                    results.append(await _run_one(eng))
            else:
                results = list(await asyncio.gather(*[_run_one(eng) for eng in engines]))

            statuses = {r.status for r in results}
            if cancel_event.is_set() or "cancelled" in statuses:
                final_status = "cancelled"
            elif statuses == {"succeeded"}:
                final_status = "succeeded"
            elif "succeeded" in statuses:
                final_status = "partial"
            elif statuses == {"timeout"}:
                final_status = "timeout"
            else:
                final_status = "failed"

            discovered = await asyncio.to_thread(
                collect_task_attachments,
                task_id,
                workdir,
                engine_ids,
                before_snapshot,
                started_at,
                [r.stdout_text for r in results],
                [r.stderr_text for r in results],
            )
            saved_attachments: list[dict[str, Any]] = []
            for att in discovered:
                db_att = self.db.add_task_attachment(
                    task_id=task_id,
                    attachment_id=att["id"],
                    kind=att["kind"],
                    filename=att["filename"],
                    mime_type=att["mime_type"],
                    size_bytes=att["size_bytes"],
                    storage_path=att["storage_path"],
                    original_path=att["original_path"],
                    sha256=att["sha256"],
                    direction="output",
                )
                if db_att:
                    saved_attachments.append(db_att)

            summary_parts: list[str] = []
            for r in results:
                cleaned = strip_attachment_markers(r.summary_text)
                if len(results) > 1:
                    summary_parts.append(f"【{r.engine_name} · {r.status}】\n{cleaned}")
                else:
                    summary_parts.append(cleaned)
            combined_summary = "\n\n".join(p for p in summary_parts if p).strip()
            if not combined_summary and saved_attachments:
                combined_summary = f"已生成 {len(saved_attachments)} 个附件文件。"
            if len(combined_summary) > max_summary:
                combined_summary = combined_summary[: max_summary - 20].rstrip() + "\n...（已截断）"

            finished_at = time.time()
            total_ms = int((finished_at - started_at) * 1000)
            self.db.update_task(
                task_id,
                status=final_status,
                summary_text=combined_summary,
                finished_at=finished_at,
            )
            self.bus.publish(
                "task_finished",
                {
                    "task_id": task_id,
                    "status": final_status,
                    "duration_ms": total_ms,
                    "attachment_count": len(saved_attachments),
                },
            )

            task_row = self.db.get_task(task_id) or {}
            msg = NotificationMessage(
                task_id=task_id,
                title=f"千问眼镜任务结果：{str(task_row.get('raw_instruction', ''))[:26]}",
                status=final_status,
                instruction=str(task_row.get("raw_instruction", ""))
                if cfg.get("notifiers", {}).get("policy", {}).get("include_instruction", True)
                else "",
                engines="、".join(e["name"] for e in engines),
                workdir=workdir if cfg.get("notifiers", {}).get("policy", {}).get("include_workdir", False) else "",
                duration_ms=total_ms,
                summary=combined_summary,
                attachments=saved_attachments,
            )
            notify_results = await self.notifier_manager.notify_all(msg)
            for nr in notify_results:
                self.db.add_notify_log(task_id, nr.channel_id, nr.channel_name, nr.success, nr.detail)
            self.bus.publish(
                "notify_finished",
                {
                    "task_id": task_id,
                    "count": len(notify_results),
                    "success_count": sum(1 for r in notify_results if r.success),
                },
            )
        finally:
            self._running_cancels.pop(task_id, None)
            self._running_futures.pop(task_id, None)

    async def cancel_task(self, task_id: str) -> bool:
        ev = self._running_cancels.get(task_id)
        if ev is not None:
            ev.set()
            return True
        return False

    async def retry_task(self, task_id: str) -> dict[str, Any] | None:
        old = self.db.get_task(task_id)
        if not old:
            return None
        return await self.submit_task(
            instruction=old["raw_instruction"],
            source="retry",
            keyword=old.get("matched_keyword", ""),
            workdir=old.get("workdir", ""),
        )

    async def shutdown(self) -> None:
        for ev in list(self._running_cancels.values()):
            ev.set()
        tasks = list(self._running_futures.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
