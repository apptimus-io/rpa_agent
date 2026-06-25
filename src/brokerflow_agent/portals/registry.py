from __future__ import annotations

from .pilot_a import PilotPortalA
from .pilot_b import PilotPortalB
from .generic import generic_portal_rules_for
from .dynamic_insurer_hub import DynamicInsurerHubRules
from .aura_playpen import AuraPlaypenPortalRules


def resolve_portal_rules(portal_id: str):
    rules = {
        AuraPlaypenPortalRules.portal_id: AuraPlaypenPortalRules(),
        DynamicInsurerHubRules.portal_id: DynamicInsurerHubRules(),
        PilotPortalA.portal_id: PilotPortalA(),
        PilotPortalB.portal_id: PilotPortalB(),
    }
    return rules.get(portal_id) or generic_portal_rules_for(portal_id)
