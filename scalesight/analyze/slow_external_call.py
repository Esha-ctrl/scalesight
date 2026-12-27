"""Slow external call: the request waits on an outside service with no timeout."""

from scalesight.analyze.base import Analyzer, external_evidence
from scalesight.models import AppMap, Finding


class SlowExternalCall(Analyzer):
    problem = "slow_external_call"
    # Containers run offline and outside services are not stubbed, so the wait cannot be measured.
    verifiable_by_load = False

    def analyze(self, app: AppMap) -> list[Finding]:
        findings = []
        for endpoint in app.endpoints:
            if calls := [c for c in endpoint.external_calls if not c.timeout]:
                findings.append(
                    self.finding(endpoint, [c.code_ref for c in calls], external_evidence(calls), "likely")
                )
        return findings
