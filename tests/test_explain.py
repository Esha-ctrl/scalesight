"""Secret redaction, the grounding check, the response cache, the cost estimate and the report."""

from types import SimpleNamespace

import pydantic
import pytest

from scalesight import config
from scalesight.explain import llm
from scalesight.models import (
    AppMap,
    CodeRef,
    Endpoint,
    Explanation,
    Finding,
    LLMExplanation,
    Prediction,
    Schema,
    Sentence,
    Stack,
)
from scalesight.report.render import render, seriousness


@pytest.mark.parametrize(
    "secret",
    [
        'const key = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345";',
        "OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz",
        "stripe = Stripe('sk_live_51Habcdefghijklmnop')",
        "aws = 'AKIAIOSFODNN7EXAMPLE'",
        "token: ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        'headers: { Authorization: "Bearer abcdefghijklmnopqrstuvwxyz123" }',
        "jwt = eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        'const dbPassword = "hunter2hunter2";',
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_known_secret_formats_are_redacted(secret):
    redacted = llm.redact(secret)
    assert llm.REDACTED in redacted
    for part in ("abcdefghijklmnop", "AKIAIOSFODNN7", "hunter2", "MIIEpAIBAAKCAQEA", "dozjgNryP4J3"):
        assert part not in redacted


def test_credentials_in_connection_strings_are_redacted_but_the_host_stays():
    text = 'new Pool({ connectionString: "postgres://admin:s3cr3t@db.example.com:5432/shop" })'
    assert (
        llm.redact(text) == 'new Pool({ connectionString: "postgres://<redacted>@db.example.com:5432/shop" })'
    )


def test_ordinary_code_is_left_alone():
    code = (
        'const tokenCount = 5;\nconst password = req.body.password;\nfetch("https://api.example.com/items")'
    )
    assert llm.redact(code) == code


def test_env_values_are_redacted_wherever_they_appear(tmp_path):
    (tmp_path / ".env").write_text('PORT=3000\nSESSION_SECRET="correct-horse-battery"\n')
    values = llm.env_values(tmp_path)
    assert values == {"correct-horse-battery"}  # too short to be a secret: 3000
    assert llm.redact("sign(token, 'correct-horse-battery')", values) == "sign(token, '<redacted>')"


def finding(refs, evidence=None) -> Finding:
    return Finding(
        problem="n_plus_one",
        endpoint="GET /api/orders",
        code_refs=refs,
        evidence=evidence or {"calls": 3},
        source="code+trace",
        confidence="confirmed",
        verifiable_by_load=True,
    )


def test_request_sends_numbered_lines_with_context_and_nothing_outside_the_app(tmp_path):
    (tmp_path / "api.ts").write_text("\n".join(f"line {n}" for n in range(1, 21)))
    refs = [
        CodeRef(file="api.ts", start_line=10, end_line=11),
        CodeRef(file="../outside.ts", start_line=1, end_line=1),
    ]
    sent = llm.request(finding(refs), tmp_path, {"capacity": {"predicted_breaking_rps": 34.5}}, set())
    (code,) = sent["code"]
    assert (code["start_line"], code["end_line"]) == (10 - llm.CONTEXT_LINES, 11 + llm.CONTEXT_LINES)
    assert code["code"].splitlines()[0] == "7 | line 7"
    assert sent["evidence"] == {"calls": 3, "capacity": {"predicted_breaking_rps": 34.5}}


SENT = {
    "problem": "over_fetching",
    "confidence": "possible",
    "source": "code+trace",
    "evidence": {"trace": {"sizes": {"1000": {"payload_bytes": 9}}, "calls": [{"library": "fetch"}]}},
    "code": [{"file": "api.ts", "start_line": 7, "end_line": 14, "code": ""}],
}


def output(*sources_per_sentence) -> LLMExplanation:
    sentences = [Sentence(text=f"s{n}", sources=list(s)) for n, s in enumerate(sources_per_sentence)]
    return LLMExplanation(explanation=sentences, impact=[], fix_diff="")


def test_sentences_citing_lines_and_fields_that_were_sent_are_grounded():
    cited = output(
        ["code:api.ts:7"], ["evidence:trace.sizes.1000.payload_bytes"], ["evidence:trace.calls.0.library"]
    )
    assert llm.ungrounded(cited, SENT) == []


def test_the_findings_own_problem_confidence_and_source_count_as_evidence():
    assert (
        llm.ungrounded(output(["evidence:confidence"], ["evidence:problem", "evidence:source"]), SENT) == []
    )


@pytest.mark.parametrize(
    "sources",
    [
        [],
        ["code:api.ts:15"],
        ["code:other.ts:7"],
        ["evidence:trace.sizes.1000000"],
        ["evidence:trace.calls.3"],
    ],
)
def test_sentences_without_a_valid_source_are_ungrounded(sources):
    assert llm.ungrounded(output(sources), SENT) == ["s0"]


def test_one_made_up_source_makes_the_sentence_ungrounded():
    assert llm.ungrounded(output(["code:api.ts:7", "evidence:nothing"]), SENT) == ["s0"]


class FakeMessages:
    def __init__(self, response):
        self.response, self.calls = response, 0

    def parse(self, **kwargs):
        self.calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def count_tokens(self, **kwargs):
        return SimpleNamespace(input_tokens=1_000)


def answer(stop_reason="end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason=stop_reason,
        parsed_output=output(["code:api.ts:7"], ["evidence:nothing"]),
        usage=SimpleNamespace(input_tokens=1_200, output_tokens=800),
    )


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "CACHE", tmp_path / "cache")
    return tmp_path / "cache"


def test_answers_are_cached_so_a_rerun_makes_no_call(cache):
    client = SimpleNamespace(messages=FakeMessages(answer()))
    first, usage = llm.explain(finding([]), SENT, client, "model-x")
    again, no_usage = llm.explain(finding([]), SENT, client, "model-x")
    assert client.messages.calls == 1 and usage["output_tokens"] == 800 and no_usage["output_tokens"] == 0
    assert first.output == again.output and again.ungrounded == ["s1"]
    assert len(list(cache.iterdir())) == 1


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (answer("refusal"), "no usable answer: refusal"),
        (answer("schema_enforcement_failed"), "no usable answer: schema_enforcement_failed"),
        (
            pydantic.ValidationError.from_exception_data("LLMExplanation", []),
            "unusable answer: ValidationError",
        ),
    ],
)
def test_unusable_answers_are_reported_and_not_cached(cache, response, error):
    result, _ = llm.explain(finding([]), SENT, SimpleNamespace(messages=FakeMessages(response)), "model-x")
    assert (result.output, result.error) == (None, error)
    assert not cache.exists() or not list(cache.iterdir())


def test_estimate_counts_only_uncached_calls(cache, monkeypatch):
    monkeypatch.setitem(config.LLM_PRICES, "model-x", (4.0, 20.0))
    client = SimpleNamespace(messages=FakeMessages(answer()))
    llm.explain(finding([]), SENT, client, "model-x")
    other = SENT | {"evidence": {"calls": 9}}
    calls, tokens, cost = llm.estimate(client, "model-x", llm.SYSTEM, [llm.message(SENT), llm.message(other)])
    assert (calls, tokens) == (1, 1_000)
    assert cost == pytest.approx((1_000 * 4.0 + config.LLM_EXPECTED_OUTPUT_TOKENS * 20.0) / 1e6)


def app_map() -> AppMap:
    ref = CodeRef(file="api.ts", start_line=1, end_line=1)
    return AppMap(
        stack=Stack(frameworks=["Express"], data_access=["pg"], unsupported=[], supported=True),
        endpoints=[Endpoint(method="GET", path="/api/orders", handler=ref, queries=[])],
        database=Schema(tables=[]),
    )


def test_findings_are_ranked_confirmed_first_then_by_how_soon_the_endpoint_breaks():
    capacity = {"GET /a": 200.0, "GET /b": 5.0}
    a, b = (
        finding([]).model_copy(update={"endpoint": "GET /a"}),
        finding([]).model_copy(update={"endpoint": "GET /b"}),
    )
    possible = b.model_copy(update={"confidence": "possible"})
    assert sorted([possible, a, b], key=lambda f: seriousness(f, capacity)) == [b, a, possible]


def test_report_shows_explanations_warns_about_ungrounded_sentences_and_escapes_html(tmp_path):
    hostile = LLMExplanation(
        explanation=[
            Sentence(text="<script>alert(1)</script> loops over orders.", sources=["code:api.ts:7"])
        ],
        impact=[Sentence(text="Slows down at about 34 requests per second.", sources=["evidence:nothing"])],
        fix_diff="--- a/api.ts\n+++ b/api.ts\n",
    )
    explained = Explanation(
        finding=finding([]), model="model-x", prompt_version="v1", output=hostile, ungrounded=["Slows down"]
    )
    prediction = Prediction(
        endpoint="GET /api/orders",
        data_size=100_000,
        from_size=100_000,
        growth_terms=True,
        latency_ms=50,
        cpu_ms={"app": 20.0},
        cpu_from="load",
        bottleneck="app",
        service_ms=20.0,
        breaking_rps=34.5,
    )
    render(
        tmp_path,
        "shop",
        tmp_path,
        app_map(),
        [finding([])],
        [1_000, 100_000],
        [],
        [prediction],
        [],
        {0: explained},
    )
    markdown, html = ((tmp_path / name).read_text(encoding="utf-8") for name in ("report.md", "report.html"))
    assert "Warning: ungrounded" in markdown and "Warning: ungrounded" in html
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "1,000, 100,000 rows" in markdown and "34 rps" in markdown
    for text in (markdown, html):
        assert "will scale" not in text and "is fine" not in text
