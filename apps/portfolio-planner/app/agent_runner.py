from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings

_SUITE_FEEDBACK_MOD: Any = False


def _load_suite_feedback() -> Any:
    global _SUITE_FEEDBACK_MOD
    if _SUITE_FEEDBACK_MOD is not False:
        return _SUITE_FEEDBACK_MOD
    candidate = Path(__file__).resolve().parents[3] / "suite" / "feedback.py"
    if not candidate.is_file():
        _SUITE_FEEDBACK_MOD = None
        return None
    spec = importlib.util.spec_from_file_location("_toolbox_suite_feedback", candidate)
    if spec is None or spec.loader is None:
        _SUITE_FEEDBACK_MOD = None
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _SUITE_FEEDBACK_MOD = mod
    return mod


def _summarize_tool_step(step: dict[str, Any]) -> dict[str, Any]:
    tool_name = str(step.get("tool_name") or (step.get("tool_info") or {}).get("name") or "tool")
    info = step.get("tool_info") or {}
    params = info.get("parameters") or {}
    detail = ""
    for key in ("Path", "path", "CommandLine", "query", "url"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            detail = val.strip()
            break
    if len(detail) > 140:
        detail = detail[:137] + "..."
    return {
        "index": step.get("step_index", 0),
        "state": step.get("state", "DONE"),
        "tool": tool_name,
        "detail": detail,
        "duration": round(float(step.get("duration_seconds") or 0.0), 2),
        "has_error": bool(info.get("error")),
    }


class DockerAgyRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._active_containers: dict[str, dict[str, Any]] = {}

    def is_running(self, scope_key: str) -> bool:
        return scope_key in self._active_containers

    async def cancel(self, scope_key: str) -> bool:
        info = self._active_containers.get(scope_key)
        if not info:
            return False
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "kill",
            info["container"],
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        return True

    def auth_mode_for_role(self, user_role: str) -> str:
        if user_role == "admin" and self.settings.admin_auth_mode != "api_key":
            return "subscription"
        return "api_key"

    async def run_turn(
        self,
        *,
        scope_key: str,
        turn_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        if scope_key in self._active_containers:
            yield {"type": "error", "error": "Another AI task is already running for your workspace."}
            return

        container_name = f"app-run-portfolio-{turn_id}"
        turn_started = time.monotonic()
        self._active_containers[scope_key] = {
            "container": container_name,
            "turn_id": turn_id,
        }
        env_file_path: Path | None = None
        fb_mod = _load_suite_feedback() if not scope_key.startswith("parse:") else None
        feedback_dir: Path | None = None
        resolved_model = model

        try:
            effective_prompt = prompt
            if fb_mod is not None:
                feedback_dir = fb_mod.create_turn_feedback_dir()
                effective_prompt = fb_mod.append_feedback_instructions(
                    prompt,
                    app_key="portfolio",
                    is_followup=bool(conversation_id),
                )
            use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
            if use_admin_oauth:
                gemini_dir = self.settings.admin_gemini_dir
                gemini_dir.mkdir(parents=True, exist_ok=True)
                agy_settings: dict[str, Any] = {
                    "showThinking": True,
                    "disableSlashCommands": True,
                }
            else:
                if not self.settings.gemini_api_key:
                    yield {"type": "error", "error": "GEMINI_API_KEY is not configured on the server."}
                    return
                gemini_dir = self.settings.users_dir / user_id / "gemini-state"
                gemini_dir.mkdir(parents=True, exist_ok=True)
                agy_settings = {
                    "modelProvider": "gemini",
                    "showThinking": True,
                    "disableSlashCommands": True,
                    "customModelsConfig": {
                        "customModels": {
                            f"gemini-helium-{tier}": {
                                "modelName": "gemini-api://gemini-helium",
                                "label": f"gemini-helium-{tier}",
                            }
                            for tier in ("low", "medium", "high", "xhigh")
                        }
                    },
                }
                fd, tmp_name = tempfile.mkstemp(prefix="portfolio-env-", suffix=".env")
                env_file_path = Path(tmp_name)
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(f"GEMINI_API_KEY={self.settings.gemini_api_key}\n")

            workspace_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                "docker",
                "run",
                "--rm",
                "--init",
                "--name",
                container_name,
                "--label",
                "wake-hub.keep-awake=true",
                "--network",
                self.settings.sandbox_network,
                "--dns",
                "1.1.1.1",
                "--dns",
                "8.8.8.8",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--memory=2g",
                "--cpus=1.5",
                "--pids-limit=256",
                "-v",
                f"{workspace_dir}:/workspace",
                "-v",
                f"{gemini_dir}:/home/student/.gemini",
            ]
            if feedback_dir is not None:
                cmd.extend(["-v", f"{feedback_dir}:/feedback"])
            if env_file_path is not None:
                cmd.extend(["--env-file", str(env_file_path)])

            cmd.extend(
                [
                    self.settings.agent_image,
                    "agy",
                    "-p",
                    effective_prompt,
                    "--output-format",
                    "stream-json",
                    "--dangerously-skip-permissions",
                    "--disable-slash-commands",
                    "--print-timeout",
                    "8m",
                    "--settings",
                    json.dumps(agy_settings),
                ]
            )
            if conversation_id:
                cmd.extend(["--conversation", conversation_id])
            if model:
                cmd.extend(["--model", model])
            is_api_helium = (not use_admin_oauth) and model.startswith("gemini-helium-")
            has_tier_suffix = model.endswith(("-low", "-medium", "-high", "-xhigh"))
            if is_api_helium and has_tier_suffix:
                cmd.extend(["--effort", model.rsplit("-", 1)[-1]])
            elif effort and not has_tier_suffix:
                cmd.extend(["--effort", effort])

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            stderr_chunks: list[str] = []

            async def _drain_stderr() -> None:
                assert proc.stderr is not None
                while True:
                    chunk = await proc.stderr.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk.decode("utf-8", errors="replace"))

            stderr_task = asyncio.create_task(_drain_stderr())
            saw_result = False
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                kind = event.get("event")
                if kind == "init":
                    init_model = (event.get("init") or {}).get("model")
                    if init_model:
                        resolved_model = str(init_model)
                    yield {
                        "type": "init",
                        "conversation_id": event.get("conversation_id", ""),
                        "model": init_model or model,
                    }
                elif kind == "step_update":
                    su = event.get("step_update") or {}
                    step_type = su.get("step_type")
                    if step_type == "agent_response" and su.get("text_delta"):
                        yield {"type": "delta", "text": su["text_delta"]}
                    elif step_type == "tool":
                        yield {"type": "step", "step": _summarize_tool_step(su)}
                elif kind == "result":
                    saw_result = True
                    res = event.get("result") or {}
                    yield {
                        "type": "result",
                        "conversation_id": res.get("conversation_id", conversation_id),
                        "status": res.get("status", "SUCCESS"),
                        "response": res.get("response", ""),
                        "error": res.get("error", ""),
                        "usage": res.get("usage") or {},
                        "duration_seconds": round(time.monotonic() - turn_started, 2),
                    }

            await stderr_task
            rc = await proc.wait()
            if not saw_result:
                err_text = "".join(stderr_chunks).strip()[-600:] or f"Agent process exited with code {rc}."
                yield {
                    "type": "result",
                    "conversation_id": conversation_id,
                    "status": "ERROR",
                    "response": "",
                    "error": err_text,
                    "usage": {},
                    "duration_seconds": round(time.monotonic() - turn_started, 2),
                }
        finally:
            self._active_containers.pop(scope_key, None)
            if fb_mod is not None and feedback_dir is not None:
                fb_mod.ingest_turn_feedback(
                    feedback_dir,
                    app_key="portfolio",
                    allowlist_file=self.settings.allowlist_file,
                    release=self.settings.sentry_release,
                    model=resolved_model,
                    user_role=user_role,
                )
            if env_file_path is not None:
                env_file_path.unlink(missing_ok=True)
