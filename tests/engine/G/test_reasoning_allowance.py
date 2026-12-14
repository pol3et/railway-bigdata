import pytest

from railway_engine.models.settings import Profile, load_settings


@pytest.mark.parametrize('effort,extra', [('low',4096), ('medium',8192), ('high',12288)])
def test_reasoning_allowance_preserves_room_for_the_typed_plan(effort, extra):
    from railway_engine.models.gateway import output_token_allowance
    profile = Profile('hosted','openai','reasoning-model',None,adapter='responses',reasoning_effort=effort)
    assert output_token_allowance(profile, load_settings(), 'analyst', 2048) == 2048 + extra
    assert output_token_allowance(profile, load_settings(), 'repair', 1024) == 1024 + extra


def test_plain_profiles_keep_their_existing_output_ceiling():
    from railway_engine.models.gateway import output_token_allowance
    profile = Profile('course','course','plain-model',None)
    assert output_token_allowance(profile,load_settings(),'analyst',2048)==2048
    for invalid in (0,True,2049):
        with pytest.raises(ValueError):
            output_token_allowance(profile,load_settings(),'analyst',invalid)
