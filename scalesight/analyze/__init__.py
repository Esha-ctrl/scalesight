"""Code analysers: each turns an app map into findings for one design problem."""

from scalesight.analyze.missing_index import MissingIndex
from scalesight.analyze.n_plus_one import NPlusOne
from scalesight.analyze.unbounded_query import UnboundedQuery
from scalesight.models import AppMap, Finding, Trace

ANALYZERS = (NPlusOne(), MissingIndex(), UnboundedQuery())


def analyze(app: AppMap, traces: list[Trace] | None = None) -> list[Finding]:
    """Findings from the code, each updated with trace evidence when traces are given."""
    return [
        analyzer.with_trace(finding, traces) if traces else finding
        for analyzer in ANALYZERS
        for finding in analyzer.analyze(app)
    ]
