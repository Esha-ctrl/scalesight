"""Connection per request: the handler creates a database client instead of reusing one."""

from scalesight.analyze.base import Analyzer, measured, traced
from scalesight.models import AppMap, Finding, Trace


class ConnectionPerRequest(Analyzer):
    problem = "connection_per_request"
    verifiable_by_load = True

    def analyze(self, app: AppMap) -> list[Finding]:
        return [
            self.finding(
                endpoint,
                [c.code_ref for c in endpoint.clients],
                {"clients": [c.library for c in endpoint.clients]},
                "likely",
            )
            for endpoint in app.endpoints
            if endpoint.clients
        ]

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        runs = traced(finding, traces)
        if not runs:
            return finding
        # The traced call follows a warm-up call, so a reused pool opens nothing new.
        opened = {t.data_size: t.connections_opened for t in runs}
        return measured(finding, {"connections_opened": opened}, any(opened.values()))
