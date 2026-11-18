"""Cards carry enough context to distinguish skills without language rules."""
from railway_engine.skills.registry import load_registry


def test_active_route_cards_have_examples_and_boundaries():
    registry=load_registry()
    for skill in registry.active.values():
        if skill.id in ('stats-compare','stats-lookup'):
            continue  # Disabled by the pending A2b prerequisite.
        card=skill.manifest['card']
        assert card['examples'] and card['not_for'], skill.id


def test_selection_requirements_do_not_capture_new_questions():
    skills=load_registry().skills
    for name in ('capabilities','document-question','project-finding','explain-change','refusal','statistics'):
        assert skills[name].manifest['requires']['selection']=='any',name
    for name in ('widget-edit','widget-undo','source-inspect'):
        assert skills[name].manifest['requires']['selection']=='widget',name
