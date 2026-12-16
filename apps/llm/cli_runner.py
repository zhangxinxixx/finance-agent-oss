"""Controlled, read-only CLI agent session gateway compatible with LLMGateway.chat_sync."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Any, Callable, Literal, Mapping
import uuid

from apps.analysis.evidence_bundle import (
    export_packet_evidence_bundle,
    export_research_evidence_bundle,
    verify_evidence_bundle,
)
from apps.llm.reader_style import with_reader_style
from apps.llm.audit import build_llm_call_audit_payload, infer_llm_caller, persist_llm_call_audit
from apps.llm.gateway import LLMResponse

logger = logging.getLogger(__name__)

_CLI_BACKENDS = {"codex", "gemini", "agy"}
_HUGE_AUDIT_CONTEXT_KEYS = {"input_payload", "review_bundle_payload", "packet_bundle"}
_BUNDLE_PATH_RE = re.compile(
    r"(?:^|[\s'\"`(=])([0-9]{2}_[A-Za-z0-9_./-]+\.(?:json|md|csv|txt)|INDEX\.md|manifest\.json)"
)


@dataclass(frozen=True)
class CLISessionConfig:
    """Configuration for read-only non-interactive CLI model sessions."""

    backend: Literal["codex", "gemini", "agy"] = "codex"
    binary: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    bundle_root: Path | None = None
    timeout_seconds: float = 900.0
    fallback_providers: tuple[str, ...] = ()

    @classmethod
    def for_report(cls, *, backend, model, reasoning_effort, bundle_root):
        if backend == "codex" and not model:
            from apps.runtime.report_model import read_report_model

            selection = read_report_model()
            model = selection.model
            reasoning_effort = reasoning_effort or selection.reasoning_effort
        return cls(backend=backend, model=model, reasoning_effort=reasoning_effort, bundle_root=bundle_root)

    def __post_init__(self) -> None:
        if self.backend not in _CLI_BACKENDS:
            raise ValueError(f"unsupported CLI backend: {self.backend!r}")
        if self.fallback_providers:
            raise ValueError("CLISessionConfig never permits fallback providers")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", stripped, flags=re.IGNORECASE | re.DOTALL).strip()
    return stripped


def _extract_usage(raw_usage: Mapping[str, Any] | None) -> dict[str, int]:
    if not isinstance(raw_usage, Mapping):
        return {}
    prompt = raw_usage.get("prompt_tokens")
    if prompt is None:
        prompt = raw_usage.get("input_tokens")
    completion = raw_usage.get("completion_tokens")
    if completion is None:
        completion = raw_usage.get("output_tokens")
    total = raw_usage.get("total_tokens")
    usage: dict[str, int] = {}
    if isinstance(prompt, int) and not isinstance(prompt, bool):
        usage["prompt_tokens"] = prompt
    if isinstance(completion, int) and not isinstance(completion, bool):
        usage["completion_tokens"] = completion
    if isinstance(total, int) and not isinstance(total, bool):
        usage["total_tokens"] = total
    elif "prompt_tokens" in usage and "completion_tokens" in usage:
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
    return usage


def _extract_text_from_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    if isinstance(value, Mapping):
        text = value.get("text") or value.get("content")
        if isinstance(text, str):
            return text
    return ""


def _record_files_read(target: list[str], value: Any) -> None:
    if isinstance(value, str):
        for match in _BUNDLE_PATH_RE.findall(value):
            if match not in target:
                target.append(match)
        return
    if isinstance(value, Mapping):
        for key in ("path", "file_path", "target", "command", "cmd"):
            if key in value:
                _record_files_read(target, value[key])
        if "arguments" in value:
            _record_files_read(target, value["arguments"])
        if "input" in value:
            _record_files_read(target, value["input"])
    elif isinstance(value, list):
        for item in value:
            _record_files_read(target, item)


def _parse_cli_events(stdout: str) -> tuple[str, dict[str, int], list[str], int]:
    """Parse Codex or Gemini/Agy JSONL events without assuming undocumented fields."""
    last_message = ""
    delta_chunks: list[str] = []
    usage: dict[str, int] = {}
    files_read: list[str] = []
    event_count = 0

    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, Mapping):
            continue
        event_count += 1
        _record_files_read(files_read, event)

        if isinstance(event.get("usage"), Mapping):
            parsed_usage = _extract_usage(event["usage"])
            if parsed_usage:
                usage = parsed_usage

        ev_type = str(event.get("type") or "")
        # Codex JSONL items
        item = event.get("item")
        if isinstance(item, Mapping):
            _record_files_read(files_read, item)
            item_type = str(item.get("type") or "")
            if item_type in {"agent_message", "assistant_message", "message"}:
                text = _extract_text_from_content(item.get("text") or item.get("content"))
                if text.strip():
                    last_message = text

        # Gemini / Agy stream-json events
        if ev_type == "result":
            text = _extract_text_from_content(
                event.get("result") or event.get("response") or event.get("text") or event.get("content")
            )
            if text.strip():
                last_message = text
        elif ev_type in {"assistant", "message"}:
            role = str(event.get("role") or "assistant")
            if role == "assistant":
                msg = event.get("message") if isinstance(event.get("message"), Mapping) else event
                text = _extract_text_from_content(
                    msg.get("content") if isinstance(msg, Mapping) else event.get("text")
                )
                if text.strip():
                    if event.get("delta") is True:
                        delta_chunks.append(text)
                    else:
                        last_message = text
        elif ev_type in {"content_block_delta", "message_delta"}:
            delta = event.get("delta")
            text = _extract_text_from_content(delta)
            if text:
                delta_chunks.append(text)

    if not last_message and delta_chunks:
        last_message = "".join(delta_chunks)
    return last_message.strip(), usage, files_read, event_count


def _build_review_sections(review_input: Mapping[str, Any]) -> dict[str, tuple[str, Any]]:
    sections: dict[str, tuple[str, Any]] = {
        "00_questions.json": ("审阅核查清单（需逐项输出 checks）", review_input.get("questions") or []),
        "01_draft_analysis.json": ("待审阅的草稿与正文（需逐项核查事实与口径）", review_input.get("analysis") or {}),
    }
    if "input_contract" in review_input:
        sections["02_review_contract.json"] = ("审阅输入契约", review_input["input_contract"])
    evidence = review_input.get("evidence")
    if isinstance(evidence, Mapping):
        section_map = (
            ("03_meta_and_catalog.json", "元数据与证据目录", ("schema_version", "snapshot_id", "trade_date", "cutoff", "report_kind", "composite_report", "evidence_catalog", "source_catalog", "url_catalog", "research_quality_standard")),
            ("04_macro_and_rates.json", "数据护照、日/周比较与宏观因果", ("macro_causal", "report_profile", "gold_workflow")),
            ("05_price_and_cross_asset.json", "价格行为、技术日线与跨资产窗口", ("price_action", "technical_daily", "tradingview_cross_asset", "auxiliary_5m_observation")),
            ("06_cme_options.json", "CME黄金期权结构与对账", ("cme_options",)),
            ("07_funds_and_energy.json", "ETF、COT、能源与补充源", ("cot_reports", "supplemental_source_features", "energy_channels")),
            ("08_news_and_priors.json", "新闻正文、补充研究与前序上下文", ("mainstream_news", "news_focus_table", "news_focus", "adaptive_research", "prior_report_contexts", "prior_review_findings")),
        )
        handled: set[str] = set()
        for fname, topic, keys in section_map:
            sub = {k: evidence[k] for k in keys if k in evidence}
            handled.update(keys)
            if sub:
                sections[fname] = (topic, sub)
        extra = {k: v for k, v in evidence.items() if k not in handled}
        if extra:
            sections["09_additional_evidence.json"] = ("其余审阅证据字段", extra)
    return sections


def _build_compact_cli_messages(
    messages: list[dict[str, Any]],
    *,
    index_markdown: str,
    bundle_kind: str,
    json_mode: bool,
) -> tuple[list[dict[str, Any]], str]:
    compact: list[dict[str, Any]] = []
    bundle_guide_injected = False
    for idx, msg in enumerate(messages):
        role = str(msg.get("role") or "user")
        content = str(msg.get("content") or "")
        stripped = content.lstrip()
        is_last = idx == len(messages) - 1
        is_json_blob = stripped.startswith("{") and stripped.rstrip().endswith("}")
        # Replace large JSON payload messages (including on revision turns) with the frozen INDEX.md guide,
        # while preserving natural-language instruction/feedback turns verbatim.
        if role == "user" and (is_json_blob or (is_last and len(content) > 20000)):
            bundle_guide_injected = True
            compact.append({
                "role": "user",
                "content": (
                    f"本次完整输入已导出为当前工作目录内的只读冻结证据包（bundle_kind={bundle_kind}）。\n"
                    "请先按需读取所需文件并核对原始数字、日期、口径与来源；不要假称已读未提供的文件。\n\n"
                    + index_markdown
                ),
            })
        else:
            compact.append({"role": role, "content": content})

    boundary = [
        "【只读冻结会话约束】",
        "1. 你的当前工作目录是本次冻结证据包，仅允许只读查看本目录内的文件；严禁访问工作目录外路径、修改任何文件或发起网络请求。",
        "2. 请先读取 `INDEX.md`、`00_meta_and_catalog.json`（或审阅包中的 `00_questions.json` / `01_draft_analysis.json`）、`01_clean_research_brief.md`（若存在）以及 `06_prior_reports/`（若存在 `latest_daily.md` / `latest_weekly.md`），再按实际矛盾按需读取其他主题文件。",
        "3. 严禁从记忆补齐缺失数据或编造未在冻结文件出现的数值、时点、URL 与权限。",
    ]
    if json_mode:
        boundary.append("4. 最终回复必须是一个完整、严格合法的 JSON 对象；不要输出 Markdown 代码围栏或额外前后说明。")
        if bundle_kind == "research_synthesis":
            boundary.append("5. 生成 JSON 前务必核对 `00_meta_and_catalog.json` 中的 `allowed_output_fields` 与合法 `evidence_catalog` ID（`report_sections` 每个主题还需包含对应的 `detailed:<topic>`）。")
    else:
        boundary.append("4. 最终回复按要求直接输出完整 Markdown 正文。")

    sections: list[str] = ["\n".join(boundary)]
    if not bundle_guide_injected:
        sections.append(f"[FROZEN BUNDLE INDEX]\n{index_markdown}")
    for item in compact:
        sections.append(f"[{item['role'].upper()}]\n{item['content']}")
    return compact, "\n\n---\n\n".join(sections)


class CLISessionGateway:
    """Drop-in gateway executing read-only non-interactive agent CLI sessions."""

    supports_evidence_bundle = True

    def __init__(
        self,
        config: CLISessionConfig | None = None,
        *,
        subprocess_runner: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config or CLISessionConfig()
        self._run_subprocess = subprocess_runner or subprocess.run

    def _binary(self) -> str:
        return self.config.binary or self.config.backend

    def _build_command(
        self,
        *,
        bundle_dir: Path,
        output_file: Path,
        model: str | None,
        reasoning_effort: str | None,
        timeout: float,
    ) -> list[str]:
        binary = self._binary()
        if self.config.backend == "codex":
            cmd = [
                binary,
                "exec",
                "-s",
                "read-only",
                "-C",
                str(bundle_dir),
                "--skip-git-repo-check",
                "--ephemeral",
                "--color",
                "never",
                "--json",
                "-o",
                str(output_file),
            ]
            if model:
                cmd.extend(["-m", model])
            if reasoning_effort:
                cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
            cmd.append("-")
            return cmd

        # gemini / agy
        cmd = [
            binary,
            "-p",
            "--mode",
            "plan",
            "--sandbox",
            "--disable-slash-commands",
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{max(1, int(timeout))}s",
        ]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        return cmd

    def chat_sync(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        provider: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        json_mode: bool = False,
        max_retries: int = 0,
        reasoning_effort: str | None = None,
        request_timeout: float | None = None,
        audit_context: Mapping[str, Any] | None = None,
    ) -> LLMResponse:
        del max_retries
        messages = with_reader_style(messages)
        call_id = str(uuid.uuid4())
        caller = str((audit_context or {}).get("caller") or infer_llm_caller())
        resolved_model = model or self.config.model or f"cli:{self.config.backend}"
        resolved_effort = reasoning_effort or self.config.reasoning_effort
        timeout = float(request_timeout or self.config.timeout_seconds)
        provider_name = f"cli:{self.config.backend}"
        started = time.monotonic()

        temp_ctx: tempfile.TemporaryDirectory[str] | None = None
        if self.config.bundle_root is not None:
            session_dir = self.config.bundle_root.resolve() / f"cli_{call_id}"
            session_dir.mkdir(parents=True, exist_ok=True)
        else:
            temp_ctx = tempfile.TemporaryDirectory(prefix="finance_cli_")
            session_dir = Path(temp_ctx.name).resolve()

        try:
            ctx_map = dict(audit_context or {})
            output_file = session_dir / "last_message.txt"
            if ctx_map.get("evidence_bundle_dir"):
                bundle_dir = Path(str(ctx_map["evidence_bundle_dir"])).resolve()
                manifest = verify_evidence_bundle(bundle_dir)
                index_markdown = (bundle_dir / "INDEX.md").read_text(encoding="utf-8")
                bundle_info = {
                    "bundle_dir": bundle_dir,
                    "bundle_sha256": manifest.get("bundle_sha256"),
                    "payload_sha256": manifest.get("payload_sha256"),
                    "bundle_kind": manifest.get("bundle_kind", "research_synthesis"),
                    "index_markdown": index_markdown,
                }
            else:
                bundle_dir = session_dir / "evidence"
                if isinstance(ctx_map.get("review_bundle_payload"), Mapping):
                    review_payload = ctx_map["review_bundle_payload"]
                    bundle_info = export_packet_evidence_bundle(
                        review_payload,
                        bundle_dir=bundle_dir,
                        title="黄金研究宏观审阅证据包",
                        sections=_build_review_sections(review_payload),
                        bundle_kind="macro_causal_review",
                        readonly=True,
                    )
                elif isinstance(ctx_map.get("packet_bundle"), Mapping):
                    pb = ctx_map["packet_bundle"]
                    bundle_info = export_packet_evidence_bundle(
                        pb["packet"],
                        bundle_dir=bundle_dir,
                        title=str(pb.get("title") or "研究证据包"),
                        sections=pb["sections"],
                        bundle_kind=str(pb.get("bundle_kind") or "packet"),
                        readonly=True,
                    )
                elif isinstance(ctx_map.get("input_payload"), Mapping):
                    bundle_info = export_research_evidence_bundle(
                        ctx_map["input_payload"],
                        bundle_dir=bundle_dir,
                        readonly=True,
                    )
                    bundle_info["bundle_kind"] = "research_synthesis"
                else:
                    bundle_info = export_packet_evidence_bundle(
                        {"messages": messages},
                        bundle_dir=bundle_dir,
                        title="只读会话输入包",
                        sections={"00_messages.json": ("输入消息列表", messages)},
                        bundle_kind="generic_messages",
                        readonly=True,
                    )

            compact_messages, cli_prompt = _build_compact_cli_messages(
                messages,
                index_markdown=str(bundle_info["index_markdown"]),
                bundle_kind=str(bundle_info.get("bundle_kind") or "research_synthesis"),
                json_mode=json_mode,
            )
            cmd = self._build_command(
                bundle_dir=bundle_dir,
                output_file=output_file,
                model=model or self.config.model,
                reasoning_effort=resolved_effort,
                timeout=timeout,
            )

            req_config = {
                "requested": {
                    "provider": provider,
                    "model": model,
                    "reasoning_effort": reasoning_effort,
                },
                "resolved": {
                    "provider": provider_name,
                    "model": resolved_model,
                    "reasoning_effort": resolved_effort,
                },
                "parameters": {
                    "execution_mode": "cli_session",
                    "cli_backend": self.config.backend,
                    "sandbox": "read-only" if self.config.backend == "codex" else "plan+sandbox",
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "json_mode": json_mode,
                    "request_timeout": timeout,
                },
            }
            safe_ctx = {k: v for k, v in ctx_map.items() if k not in _HUGE_AUDIT_CONTEXT_KEYS}
            safe_ctx.update({
                "execution_mode": "cli_session",
                "cli_backend": self.config.backend,
                "bundle_dir": str(bundle_dir),
                "bundle_sha256": bundle_info.get("bundle_sha256"),
                "payload_sha256": bundle_info.get("payload_sha256"),
                "prompt_sha256": sha256(cli_prompt.encode("utf-8")).hexdigest(),
            })

            def _record_audit(
                status: str,
                *,
                response_text: str | None,
                usage: dict[str, int] | None,
                latency_ms: int,
                error: Exception | None,
                files_read: list[str],
                event_count: int,
                transcript_sha256: str | None,
            ) -> str | None:
                audit_ctx = {
                    **safe_ctx,
                    "files_read": files_read,
                    "event_count": event_count,
                    "transcript_sha256": transcript_sha256,
                }
                attempts = [{
                    "provider": provider_name,
                    "model": resolved_model,
                    "reasoning_effort": resolved_effort,
                    "attempt": 1,
                    "status": status,
                    "latency_ms": latency_ms,
                    **({"error_type": type(error).__name__, "error_message": str(error)} if error else {}),
                }]
                payload = build_llm_call_audit_payload(
                    call_id=call_id,
                    status=status,
                    caller=caller,
                    messages=compact_messages,
                    request_config=req_config,
                    response_text=response_text,
                    usage=usage,
                    latency_ms=latency_ms,
                    attempts=attempts,
                    error=error,
                    audit_context=audit_ctx,
                )
                return persist_llm_call_audit(payload)

            files_read: list[str] = []
            event_count = 0
            transcript_sha256: str | None = None
            usage: dict[str, int] = {}
            try:
                proc = self._run_subprocess(
                    cmd,
                    input=cli_prompt,
                    text=True,
                    capture_output=True,
                    cwd=str(bundle_dir),
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                latency_ms = int((time.monotonic() - started) * 1000)
                err = TimeoutError(f"CLI session timed out after {timeout}s")
                raw_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                if raw_out:
                    _, usage, files_read, event_count = _parse_cli_events(raw_out)
                    transcript_sha256 = sha256(raw_out.encode("utf-8")).hexdigest()
                _record_audit(
                    "unknown",
                    response_text=None,
                    usage=usage,
                    latency_ms=latency_ms,
                    error=err,
                    files_read=files_read,
                    event_count=event_count,
                    transcript_sha256=transcript_sha256,
                )
                raise err from exc

            latency_ms = int((time.monotonic() - started) * 1000)
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
            transcript_sha256 = sha256(stdout.encode("utf-8")).hexdigest() if stdout else None
            parsed_text, usage, files_read, event_count = _parse_cli_events(stdout)

            # Verify frozen evidence bundle was never modified during the CLI session.
            verify_evidence_bundle(bundle_dir)

            if proc.returncode != 0:
                err = RuntimeError(
                    f"CLI session ({self.config.backend}) failed with exit code {proc.returncode}: "
                    f"{(stderr or stdout)[-400:].strip()}"
                )
                _record_audit(
                    "failed",
                    response_text=parsed_text or None,
                    usage=usage,
                    latency_ms=latency_ms,
                    error=err,
                    files_read=files_read,
                    event_count=event_count,
                    transcript_sha256=transcript_sha256,
                )
                raise err

            content = ""
            if self.config.backend == "codex" and output_file.is_file():
                content = output_file.read_text(encoding="utf-8").strip()
            if not content:
                content = parsed_text
            if not content:
                err = ValueError("cli_session_empty_response")
                _record_audit(
                    "failed",
                    response_text=None,
                    usage=usage,
                    latency_ms=latency_ms,
                    error=err,
                    files_read=files_read,
                    event_count=event_count,
                    transcript_sha256=transcript_sha256,
                )
                raise err

            if json_mode:
                content = _strip_json_fences(content)
                try:
                    parsed_json = json.loads(content)
                except json.JSONDecodeError as exc:
                    err = ValueError(f"cli_session_invalid_json_output: {exc}")
                    _record_audit(
                        "failed",
                        response_text=content,
                        usage=usage,
                        latency_ms=latency_ms,
                        error=err,
                        files_read=files_read,
                        event_count=event_count,
                        transcript_sha256=transcript_sha256,
                    )
                    raise err from exc
                if not isinstance(parsed_json, dict):
                    err = ValueError("cli_session_json_must_be_object")
                    _record_audit(
                        "failed",
                        response_text=content,
                        usage=usage,
                        latency_ms=latency_ms,
                        error=err,
                        files_read=files_read,
                        event_count=event_count,
                        transcript_sha256=transcript_sha256,
                    )
                    raise err

            audit_id = _record_audit(
                "success",
                response_text=content,
                usage=usage,
                latency_ms=latency_ms,
                error=None,
                files_read=files_read,
                event_count=event_count,
                transcript_sha256=transcript_sha256,
            )
            logger.info(
                "CLI session success: backend=%s model=%s latency=%dms files_read=%d tokens=%s",
                self.config.backend,
                resolved_model,
                latency_ms,
                len(files_read),
                usage.get("total_tokens", "unknown"),
            )
            return LLMResponse(
                content=content,
                model=resolved_model,
                provider=provider_name,
                usage=usage,
                latency_ms=latency_ms,
                reasoning_effort=resolved_effort,
                audit_id=audit_id,
            )
        finally:
            if temp_ctx is not None:
                temp_ctx.cleanup()


__all__ = ["CLISessionConfig", "CLISessionGateway"]
