from datetime import UTC, datetime, timedelta
from tests.engine.BT.fixtures import QUESTION as LONG_QUESTION

QUESTION = LONG_QUESTION.replace('2023', '2014')


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=60)).isoformat()
