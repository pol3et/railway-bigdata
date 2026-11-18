"""Pinned host attribution for typed or model-selected skills."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Selection:
    skill: object
    registry_digest: str
    route: str
    selected_by: str
    rule: str
    shortlist: tuple[str, ...] = ()
    chain_index: int = 0

    def entry(self):
        return dict(skill_id=self.skill.id, skill_version=self.skill.version, skill_digest=self.skill.digest,
                    registry_digest=self.registry_digest, selected_by=self.selected_by, rule=self.rule,
                    shortlist=list(self.shortlist), rule_margin=None, classifier_used=self.selected_by == 'model', ambiguity=None,
                    decision='refuse' if self.route == 'unavailable' else 'proceed',
                    chain_index=self.chain_index, first_tool_seq=None, last_tool_seq=None)
