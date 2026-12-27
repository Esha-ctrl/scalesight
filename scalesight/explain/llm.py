"""Grounded explanations and fix suggestions for findings: secrets redacted, responses cached on disk.

Only the finding, its code lines (with a few lines around them) and its evidence are sent. Each
sentence that comes back must cite a code line or an evidence field that was sent; sentences that do
not are listed as ungrounded and shown with a warning.
"""

import hashlib
import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import TypeVar

import anthropic
import pydantic
from dotenv import load_dotenv

from scalesight import config
from scalesight.models import Explanation, Finding, LLMExplanation

T = TypeVar("T", bound=pydantic.BaseModel)
ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "llm_cache"
PROMPT_VERSION = "explain_v1"
SYSTEM = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
CONTEXT_LINES = 3  # shown above and below each code reference
REDACTED = "<redacted>"
FINDING_FIELDS = ("problem", "confidence", "source")  # sent beside the evidence; citable as evidence:<field>
MIN_ENV_VALUE = 8  # shorter .env values (ports, "true") are not secrets and would redact ordinary text

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),  # Anthropic, OpenAI
    re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}"),  # Stripe
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),  # Slack
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),  # Google
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),  # SendGrid
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    re.compile(r"(?<=Bearer )[A-Za-z0-9._~+/-]{16,}=*"),
]
CONNECTION_CREDENTIALS = re.compile(r"\b([a-z][a-z0-9+.-]*://)[^\s:/@'\"`]+:[^\s@/'\"`]+@", re.I)
SECRET_ASSIGNMENT = re.compile(
    r"""(\b\w*(?:key|secret|token|passw(?:or)?d|pwd|credential)\w*["']?\s*[:=]\s*)(["'`])[^"'`\s]{6,}\2""",
    re.I,
)


def redact(text: str, values: Iterable[str] = ()) -> str:
    """`text` with known secret formats, credentials in URLs, quoted values of secret-looking names and
    the given values (such as the app's .env values) replaced by <redacted>."""
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = CONNECTION_CREDENTIALS.sub(rf"\1{REDACTED}@", text)
    return SECRET_ASSIGNMENT.sub(rf"\1\2{REDACTED}\2", text)


def env_values(app_dir: Path) -> set[str]:
    """Values in the app's .env files, only so they can be redacted; never printed or stored."""
    values = set()
    for file in app_dir.glob(".env*"):
        if file.is_file():
            for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
                _, sep, value = line.partition("=")
                value = value.strip().strip("\"'")
                if sep and len(value) >= MIN_ENV_VALUE:
                    values.add(value)
    return values


def numbered_lines(lines: list[str], start: int, end: int) -> str:
    """Lines start..end (counted from 1), each prefixed with its number, as sent to the model."""
    return "\n".join(f"{n} | {lines[n - 1]}" for n in range(start, end + 1))


def request(finding: Finding, app_dir: Path, extra_evidence: dict, secrets: set[str]) -> dict:
    """The JSON object sent about one finding."""
    code = []
    root = app_dir.resolve()
    for ref in finding.code_refs:
        path = (root / ref.file).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        start, end = max(1, ref.start_line - CONTEXT_LINES), min(len(lines), ref.end_line + CONTEXT_LINES)
        numbered = numbered_lines(lines, start, end)
        code.append(
            {"file": ref.file, "start_line": start, "end_line": end, "code": redact(numbered, secrets)}
        )
    evidence = json.loads(redact(json.dumps(finding.evidence | extra_evidence, default=str), secrets))
    return {
        "problem": finding.problem,
        "endpoint": finding.endpoint,
        "confidence": finding.confidence,
        "source": finding.source,
        "evidence": evidence,
        "code": code,
    }


def ungrounded(output: LLMExplanation, sent: dict) -> list[str]:
    """Sentences with no source, or citing a code line or evidence field that was not sent. The finding's
    own problem, confidence and source count as evidence fields."""
    lines = {(c["file"], n) for c in sent["code"] for n in range(c["start_line"], c["end_line"] + 1)}

    def valid(source: str) -> bool:
        kind, _, where = source.partition(":")
        if kind == "code":
            file, _, line = where.rpartition(":")
            return line.isdigit() and (file, int(line)) in lines
        node = {field: sent[field] for field in FINDING_FIELDS} | sent["evidence"]
        for key in where.split(".") if kind == "evidence" else [None]:
            if isinstance(node, dict) and key in node:
                node = node[key]
            elif isinstance(node, list) and key is not None and key.isdigit() and int(key) < len(node):
                node = node[int(key)]
            else:
                return False
        return True

    return [
        s.text for s in output.explanation + output.impact if not (s.sources and all(map(valid, s.sources)))
    ]


def client_and_model() -> tuple[anthropic.Anthropic, str]:
    """API client and model from .env (LLM_API_KEY, LLM_MODEL); see .env.example."""
    load_dotenv(ROOT / ".env")
    key, model = os.environ.get("LLM_API_KEY"), os.environ.get("LLM_MODEL")
    if not key or not model:
        raise SystemExit("Set LLM_API_KEY and LLM_MODEL in .env (copy .env.example) to call the LLM.")
    if model not in config.LLM_PRICES:
        raise SystemExit(f"No price for {model} in config.LLM_PRICES, so the cost cannot be estimated.")
    return anthropic.Anthropic(api_key=key), model


def cache_path(model: str, system: str, content: str) -> Path:
    key = hashlib.sha256("\n".join((model, system, content)).encode()).hexdigest()
    return CACHE / f"{key}.json"


def message(sent: dict) -> str:
    return json.dumps(sent, indent=1, sort_keys=True)  # sorted, so the same finding gives the same cache key


def estimate(
    client: anthropic.Anthropic, model: str, system: str, contents: list[str]
) -> tuple[int, int, float]:
    """(uncached calls, their input tokens, estimated USD) before anything is spent; counting is free."""
    pending = [c for c in contents if not cache_path(model, system, c).is_file()]
    tokens = sum(
        client.messages.count_tokens(
            model=model, system=system, messages=[{"role": "user", "content": c}]
        ).input_tokens
        for c in pending
    )
    return len(pending), tokens, cost_usd(model, tokens, len(pending) * config.LLM_EXPECTED_OUTPUT_TOKENS)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = config.LLM_PRICES[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1e6


def check_budget(
    client: anthropic.Anthropic, model: str, system: str, contents: list[str], over_budget_agreed: bool
) -> None:
    """Print the estimate and stop if it is over config.LLM_BUDGET_USD and not agreed (--yes)."""
    calls, tokens, cost = estimate(client, model, system, contents)
    print(
        f"{len(contents)} requests, {calls} not cached: {tokens:,} input tokens, about ${cost:.2f}, {model}"
    )
    if cost > config.LLM_BUDGET_USD and not over_budget_agreed:
        raise SystemExit(
            f"That is over the ${config.LLM_BUDGET_USD:.2f} budget: rerun with --yes once it is agreed."
        )


def spent(model: str, usages: list[dict]) -> dict:
    """What a run's calls used; cached answers count as no call."""
    input_tokens, output_tokens = (sum(u[key] for u in usages) for key in ("input_tokens", "output_tokens"))
    return {
        "api_calls": sum(bool(u["input_tokens"]) for u in usages),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": round(cost_usd(model, input_tokens, output_tokens), 4),
    }


def ask(
    system: str, content: str, schema: type[T], client: anthropic.Anthropic, model: str
) -> tuple[T | None, str | None, dict]:
    """(answer, error, token usage) for one request, from the cache or one API call. Only usable
    answers are cached, so a rerun tries again after a refusal or an off-schema answer."""
    cached = cache_path(model, system, content)
    usage = {"input_tokens": 0, "output_tokens": 0}
    if cached.is_file():
        return schema.model_validate_json(cached.read_text(encoding="utf-8")), None, usage
    try:
        response = client.messages.parse(
            model=model,
            max_tokens=config.LLM_MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": config.LLM_EFFORT},
            output_format=schema,
        )
    except (pydantic.ValidationError, json.JSONDecodeError) as error:  # output cut off or off-schema
        return None, f"unusable answer: {error.__class__.__name__}", usage
    usage = {"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        return None, f"no usable answer: {response.stop_reason}", usage  # e.g. refusal
    CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_text(response.parsed_output.model_dump_json(indent=1), encoding="utf-8")
    return response.parsed_output, None, usage


def explain(
    finding: Finding, sent: dict, client: anthropic.Anthropic, model: str
) -> tuple[Explanation, dict]:
    """The explanation of one finding, from the cache or one API call, and that call's token usage."""
    output, error, usage = ask(SYSTEM, message(sent), LLMExplanation, client, model)
    result = Explanation(
        finding=finding, model=model, prompt_version=PROMPT_VERSION, output=output, error=error
    )
    if output:
        result.ungrounded = ungrounded(output, sent)
    return result, usage
