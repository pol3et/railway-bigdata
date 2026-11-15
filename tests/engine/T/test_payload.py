"""Wire encoding tests: decimal transport must never introduce binary rounding."""
from datetime import date
from decimal import Decimal
from uuid import UUID
import pytest
from railway_engine.db.time import encode_payload


def test_decimal_uuid_date_transport_keeps_exact_lexemes():
    value = Decimal('12345678901234567890.12345678901234567890')
    assert encode_payload({'amount':value,'id':UUID(int=1),'day':date(2026,1,1)}) == {
        'amount':'12345678901234567890.12345678901234567890',
        'id':'00000000-0000-0000-0000-000000000001','day':'2026-01-01'}


@pytest.mark.parametrize('value',[0.1,{'rows':[{'amount':float('nan')}]},Decimal('Infinity'),Decimal('NaN')])
def test_lossy_or_nonfinite_numeric_input_refused(value):
    with pytest.raises(ValueError):
        encode_payload(value)


def test_encoding_does_not_mutate_callers_payload():
    payload={'items':[{'amount':Decimal('0.10')}]}
    assert encode_payload(payload)=={'items':[{'amount':'0.10'}]}
    assert payload['items'][0]['amount']==Decimal('0.10')
