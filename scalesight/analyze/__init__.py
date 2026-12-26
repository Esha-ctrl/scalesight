"""Code analysers: each turns an app map into findings for one design problem."""

from scalesight.analyze.missing_index import MissingIndex
from scalesight.analyze.n_plus_one import NPlusOne
from scalesight.analyze.unbounded_query import UnboundedQuery
from scalesight.models import AppMap, Finding

ANALYZERS = (NPlusOne(), MissingIndex(), UnboundedQuery())


def analyze(app: AppMap) -> list[Finding]:
    return [finding for analyzer in ANALYZERS for finding in analyzer.analyze(app)]
