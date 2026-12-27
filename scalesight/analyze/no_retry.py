"""No retry or fallback: one outside service failing fails the request."""

from scalesight.analyze.base import Analyzer, external_evidence
from scalesight.models import AppMap, Finding


class NoRetry(Analyzer):
    problem = "no_retry"
    verifiable_by_load = False  # checked by fault injection, not by load

    def analyze(self, app: AppMap) -> list[Finding]:
        axios_retry = "axios-retry" in app.dependencies  # retries every axios request once installed
        findings = []
        for endpoint in app.endpoints:
            calls = [
                c
                for c in endpoint.external_calls
                if not (c.retry or c.fallback or (axios_retry and c.library == "axios"))
            ]
            if calls:
                findings.append(
                    self.finding(endpoint, [c.code_ref for c in calls], external_evidence(calls), "possible")
                )
        return findings
