"""Domain errors retain useful outcomes without leaking driver diagnostics."""
import psycopg
from railway_engine.api.stream.ask_store import error


def test_integer_overflow_is_a_safe_invalid_argument():
    result=error(psycopg.errors.NumericValueOutOfRange('private value')).result()
    assert result=={'error':{'code':'INVALID_ARGUMENT','message':'The Ask action is invalid.','retryable':False}}
