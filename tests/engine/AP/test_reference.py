import pytest
from railway_engine.ask.catalogue import ReferenceData
from .fixtures import TERRITORIES

def test_a1_reference_set_resolves_composition():
    sets={'schema_version':1,'sets':[
        {'id':'eu_members','mode':'reference','composition':'eu27_2020','members':[]},
        {'id':'eu27_2020','mode':'fixed','composition':'EU27_2020','members':['HU','AT']}]}
    ref=ReferenceData(territories=TERRITORIES,sets=sets)
    assert ref.members('eu_members','2025') == ['AT','HU']

def test_cyclic_set_fails_closed():
    ref=ReferenceData(territories=TERRITORIES,sets={'sets':[{'id':'loop','mode':'reference','composition':'loop','members':[]}]})
    with pytest.raises(ValueError,match='Cyclic'): ref.members('loop','2025')

def test_territory_string_names_match_whole_name():
    ref=ReferenceData(territories=TERRITORIES)
    assert ref.exact_territories('Australia')[0]['code']=='AU'
    assert ref.exact_territories('A')==[]

def test_exact_not_held_alias_is_a_collision_candidate():
    ref=ReferenceData(territories={'territories':[{'code':'CI','names':{'en':"Côte d’Ivoire"},'aliases':{'en':['Ivory Coast']}}]})
    assert ref.exact_territories('Ivory Coast')[0]['code']=='CI'
