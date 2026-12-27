"""Data passed between pipeline stages."""

from typing import Literal

from pydantic import BaseModel, model_validator


class CodeRef(BaseModel):
    file: str  # relative to the app root, forward slashes
    start_line: int
    end_line: int


class QueryCall(BaseModel):
    library: Literal["prisma", "drizzle", "pg"]
    model: str | None  # Table.model it targets; for raw SQL the table it names, if exactly one
    operation: str  # e.g. "findMany", "select", "insert"
    args: list[str]  # Prisma / relational Drizzle: option keys; Drizzle builder: chained methods
    filters: list[str] = []  # fields or columns it filters on, as the code names them
    sorts: list[str] = []  # fields or columns it orders by
    sql: str | None = None  # literal SQL text, when the query is raw SQL
    picks_columns: bool | None = None  # reads named columns only; False: whole rows; None: not a read
    code_ref: CodeRef
    loop: CodeRef | None = None  # loop or iteration callback it runs in, possibly in a calling function


class ExternalCall(BaseModel):
    library: str  # "fetch", "axios", "openai", ...
    target: str | None  # the URL, when the code spells it out
    paid: bool  # an API billed per call: AI models, SMS, email
    timeout: bool  # a timeout or abort signal is set on the call or its client
    retry: bool  # retried by the SDK itself, a retry helper or a retry loop
    fallback: bool  # a failure is caught (try/catch or .catch) instead of failing the request
    code_ref: CodeRef
    loop: CodeRef | None = None


class ClientCreation(BaseModel):
    """A database client created while a request is handled, rather than once at start-up."""

    library: str  # "pg Pool", "pg Client", "PrismaClient"
    code_ref: CodeRef


class Endpoint(BaseModel):
    method: str  # "ANY" when the handler does not branch on the method
    path: str  # dynamic segments as {id}, catch-all as {slug*}
    handler: CodeRef
    queries: list[QueryCall]
    external_calls: list[ExternalCall] = []
    clients: list[ClientCreation] = []
    caching: list[str] = []  # signs of a cache on the handler's path, e.g. "unstable_cache", "Cache-Control"


class Finding(BaseModel):
    problem: str  # e.g. "n_plus_one"
    endpoint: str  # "GET /api/orders"
    code_refs: list[CodeRef]
    evidence: dict  # analyser-specific facts
    source: Literal["code", "trace", "code+trace"]
    confidence: Literal["confirmed", "likely", "possible"]
    verifiable_by_load: bool


class Column(BaseModel):
    field: str  # name in the ORM schema
    name: str  # name in the database
    type: str
    nullable: bool


class Index(BaseModel):
    columns: list[str]
    unique: bool


class ForeignKey(BaseModel):
    columns: list[str]
    references_table: str
    references_columns: list[str]


class Table(BaseModel):
    name: str
    model: str  # name the code uses: Prisma model, Drizzle table variable, or the SQL table name
    columns: list[Column]
    primary_key: list[str]
    indexes: list[Index]
    foreign_keys: list[ForeignKey]


class Schema(BaseModel):
    tables: list[Table]


class Stack(BaseModel):
    frameworks: list[str]
    data_access: list[str]
    unsupported: list[str]  # parts of the app v1 does not check, shown in the report
    supported: bool


class AppMap(BaseModel):
    stack: Stack
    endpoints: list[Endpoint]
    database: Schema
    dependencies: list[str] = []  # package.json dependencies and devDependencies
    backup_hints: list[str] = []  # "file: what" for signs of database backups or a managed database


class PlanNode(BaseModel):
    node_type: str  # e.g. "Seq Scan", "Index Scan", "Sort"
    relation: str | None
    index: str | None
    filter: str | None
    actual_rows: float
    loops: float
    rows_removed_by_filter: float


class Plan(BaseModel):
    """One statement's EXPLAIN (ANALYZE, BUFFERS) plan, logged by auto_explain while the app ran it."""

    query: str
    duration_ms: float
    shared_hit_blocks: int
    shared_read_blocks: int
    nodes: list[PlanNode]


class TracedQuery(BaseModel):
    sql: str  # normalised by pg_stat_statements: constants become $1, $2, ...
    calls: int
    total_ms: float
    rows: int


class HeldLoad(BaseModel):
    offered_rps: int
    achieved_rps: float
    p95_ms: float
    error_rate: float
    cpu_ms: dict[str, float]  # CPU per request by container role, idle background subtracted
    idle_cpu_ms_per_s: dict[str, float]  # each container's CPU with no requests, just before


class Service(BaseModel):
    samples: int  # calls measured in a row
    median_latency_ms: float
    cpu_ms: dict[str, float]  # CPU per request by container role: app, db, proxy
    load: HeldLoad | None = None  # the same endpoint held at a steady rate; None: too slow, or not measured


class Trace(BaseModel):
    endpoint: str
    data_size: int
    url: str
    status: int  # 0: no answer (connection dropped or timed out)
    latency_ms: float
    payload_bytes: int
    connections_opened: int
    queries: list[TracedQuery]
    plans: list[Plan]
    app_restarts: int | None = None  # during the warm-up and timed calls; None: not recorded (older runs)
    service: Service | None = None  # None: the endpoint failed, or the run predates this measurement


class LoadStep(BaseModel):
    target_rps: int
    achieved_rps: float
    requests: int
    failures: int
    p95_ms: float
    median_ms: float

    @property
    def error_rate(self) -> float:
        return self.failures / self.requests if self.requests else 1.0


class LoadTest(BaseModel):
    endpoint: str
    url: str
    data_size: int
    repeat: int
    steps: list[LoadStep]
    stopped: Literal["broke", "max_rps", "generator_limited", "app_crashed"]
    breaking_rps: int | None  # target of the first step over the limits; None if it never broke


class Prediction(BaseModel):
    endpoint: str
    data_size: int  # the size predicted for
    from_size: int  # the size of the trace the prediction starts from
    growth_terms: bool
    latency_ms: float  # median of one request at a time
    cpu_ms: dict[str, float]  # CPU per request by container role
    cpu_from: Literal["load", "one_at_a_time"]  # which measurement cpu_ms starts from
    bottleneck: str  # the role whose CPU share per request is largest
    service_ms: float  # the bottleneck's CPU per request divided by its CPU limit
    breaking_rps: float  # 0: over the p95 limit even with no queueing


class Sentence(BaseModel):
    text: str
    sources: list[str]  # "code:<file>:<line>" or "evidence:<dotted.path>"


class LLMExplanation(BaseModel):
    """What the LLM returns for one finding; every sentence names where it comes from."""

    explanation: list[Sentence]  # plain language, for someone who is not an expert
    impact: list[Sentence]  # what users would notice, and roughly when
    fix_diff: str  # unified diff against the files shown; empty if the code shown is not enough


class Explanation(BaseModel):
    finding: Finding
    model: str
    prompt_version: str
    output: LLMExplanation | None  # None: no usable answer (see error)
    ungrounded: list[str] = []  # sentences citing no code line or evidence field that was sent
    error: str | None = None


Problem = Literal[
    "n_plus_one",
    "missing_index",
    "unbounded_query",
    "over_fetching",
    "no_cache",
    "connection_per_request",
    "slow_external_call",
    "no_rate_limit",
    "no_retry",
    "no_backup",
]


class Label(BaseModel):
    """A problem confirmed by hand in a benchmark app: the ground truth reviewers are scored against."""

    problem: Problem
    endpoint: str  # "GET /api/orders", or "(whole app)"
    origin: Literal["planted", "natural"]
    confirmed_by: str  # what was read and measured to confirm it
    code_refs: list[CodeRef] = []


class Source(BaseModel):
    kind: Literal["generated", "repo"]
    licence: str
    tool: str | None = None  # generated: Cursor, Claude Code or Bolt, with version and model
    prompt: str | None = None  # generated: file in benchmark/prompts
    url: str | None = None  # repo
    commit: str | None = None  # repo: the exact commit downloaded


class Manifest(BaseModel):
    """benchmark/manifests/<app>.yaml. An app from benchmark/apps has a source; a paired variant
    instead names its base app and the patch that makes it, and is built in benchmark/variants."""

    app: str
    source: Source | None = None
    base: str | None = None
    patch: str | None = None  # file in benchmark/patches
    run: dict = {}  # overrides of the detected install, build, start and migrate commands
    requests: dict[str, dict] = {}  # request to send to an endpoint that changes data
    problems: list[Label] = []

    @model_validator(mode="after")
    def source_or_base(self) -> "Manifest":
        if (self.source is None) == (self.base is None) or (self.base is None) != (self.patch is None):
            raise ValueError("give either source, or base and patch")
        return self


class BaselineFinding(BaseModel):
    problem: Problem
    endpoint: str  # copied from the endpoint list given, or "(whole app)"
    file: str
    line: int
    reason: str


class BaselineReview(BaseModel):
    """What the LLM-only reviewer returns for one app."""

    findings: list[BaselineFinding]
