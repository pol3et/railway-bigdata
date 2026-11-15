"""Small synthetic component handlers used to test the real worker process."""

import time


def echo(ctx, payload):
    return {"value": 1}


def slow(ctx, payload):
    time.sleep(30)
    return {"value": 2}


def invalid(ctx, payload):
    return {"value": "invalid"}
