"""Settings for every run: images, resource limits, seeds and data sizes."""

POSTGRES_IMAGE = "postgres:18.7"

NODE_IMAGE = "node:24.24.0-bookworm"


LABEL = "scalesight"  # every container, network and image this project creates carries LABEL=1

RUN_LABEL = "scalesight.run"


# (CPUs, memory) per container, fixed so results compare across apps.

LIMITS = {"app": (1.0, "2g"), "db": (1.0, "2g"), "proxy": (0.5, "256m"), "loadgen": (1.0, "2g")}


APP_PORT = 3000  # port the app listens on inside its container

DB_USER, DB_PASSWORD, DB_NAME = "app", "app", "app"  # throwaway credentials for the offline database

DB_ADMIN = "postgres"  # ScaleSight's own statistics queries run as this role, so they can be told apart


SEED = 20261226
BOOTSTRAP_RESAMPLES = 10_000  # over apps, for 95% confidence intervals

DATA_SIZES = (1_000, 100_000, 1_000_000)


BUILD_TIMEOUT_S = 1800

READY_TIMEOUT_S = 180

REQUEST_TIMEOUT_S = 60
# Service time: CPU used per request, from the containers' CPU counters around this many calls in a row
# (fewer if they take longer than SERVICE_SECONDS; the first calls run slower while Node compiles).
SERVICE_SAMPLES = 100
SERVICE_SECONDS = 15
# Service time under load (docs/design.md, ADR-010): each endpoint is held for HOLD_SECONDS at the rate
# where its one-at-a-time CPU says the busiest container would be HOLD_BUSY busy, at most HOLD_MAX_RPS;
# endpoints that would break under HOLD_MIN_RPS are not held. Idle CPU, measured for IDLE_SECONDS just
# before, is subtracted.
HOLD_BUSY = 0.4
HOLD_MIN_RPS = 2
HOLD_MAX_RPS = 100
HOLD_SECONDS = 20
IDLE_SECONDS = 10

# A read that costs this much database time on every request is worth caching (docs/design.md, ADR-011).
EXPENSIVE_READ_MS = 10


# Load tests. An endpoint breaks at the first step whose p95 or error rate is over the limit.

P95_LIMIT_MS = 1000

ERROR_RATE_LIMIT = 0.01

START_RPS = 1

STEP_FACTOR = 1.5  # each step offers 1.5x the last, rounded up, and at least one request per second more

STEP_SECONDS = 60

STEP_SETTLE_S = 5  # after changing the rate, not measured

MAX_RPS = 500

LOAD_REPEATS = 3

LOAD_DATA_SIZE = 100_000
FIX_CHECK_ROWS = 1_000  # rows for the functional check of a fixed app: small answers, compared whole

# A step that sends less than this share of its target with healthy latency is limited by the load
# generator, not the app, and ends the test without a breaking point.

GENERATOR_SHORTFALL = 0.8


# LLM explanations (docs/design.md, ADR-012). The model and key come from .env.
LLM_EFFORT = "medium"
LLM_MAX_TOKENS = 16_000
LLM_BUDGET_USD = 2.0  # ask before a run expected to cost more
LLM_EXPECTED_OUTPUT_TOKENS = 3_000  # per call, thinking included; only for the cost estimate
# USD per million tokens (input, output), from Anthropic's price list on 2026-12-27.
LLM_PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5-6": (4.0, 20.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
