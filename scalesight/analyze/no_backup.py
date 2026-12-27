"""No backups: nothing in the app's code or configuration backs up the database."""

from scalesight.analyze.base import Analyzer
from scalesight.models import AppMap, Finding

WHOLE_APP = "(whole app)"


class NoBackup(Analyzer):
    problem = "no_backup"
    verifiable_by_load = False  # a design-level flag only

    def analyze(self, app: AppMap) -> list[Finding]:
        if app.backup_hints:
            return []
        evidence = {"looked_for": "dump tools in scripts, compose files and CI; a managed database host"}
        return [
            Finding(
                problem=self.problem,
                endpoint=WHOLE_APP,
                code_refs=[],
                evidence=evidence,
                source="code",
                confidence="possible",
                verifiable_by_load=False,
            )
        ]
