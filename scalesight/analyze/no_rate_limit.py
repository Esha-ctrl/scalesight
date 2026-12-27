"""No rate limit on paid calls: any caller can run up the bill for an API charged per call."""

from scalesight.analyze.base import Analyzer, external_evidence
from scalesight.models import AppMap, Finding

RATE_LIMIT_PACKAGES = {
    "express-rate-limit",
    "express-slow-down",
    "rate-limiter-flexible",
    "@upstash/ratelimit",
    "next-rate-limit",
    "limiter",
    "bottleneck",
}


class NoRateLimit(Analyzer):
    problem = "no_rate_limit"
    verifiable_by_load = False

    def analyze(self, app: AppMap) -> list[Finding]:
        limiters = sorted(RATE_LIMIT_PACKAGES & set(app.dependencies))
        findings = []
        for endpoint in app.endpoints:
            if calls := [c for c in endpoint.external_calls if c.paid]:
                evidence = external_evidence(calls) | {"rate_limit_packages": limiters}
                # With a rate-limit package installed it may cover this route; that is not checked.
                confidence = "possible" if limiters else "likely"
                findings.append(self.finding(endpoint, [c.code_ref for c in calls], evidence, confidence))
        return findings
