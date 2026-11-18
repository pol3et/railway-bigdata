from tests.engine.AP.test_compile import compile


def test_compiled_reading_leaves_label_to_presentation():
    reading = compile().understood_as
    assert 'Hungary' in reading and 'Austria' in reading
    assert not reading.startswith('Understood as:')
