"""Keyless search with a killable worker, bounded retry and ordinary lead checks."""
import asyncio
import json
from pathlib import Path
import sys
import time

from .provider import ProviderError, normalize, validate_query

MAX_BYTES = 256 * 1024


async def run_worker(query, *, timeout_s):
    # ddgs is synchronous and owns threads: cancelling to_thread would leave
    # outbound work running. A child can be killed and reaped before settlement.
    worker = Path(__file__).with_name('ddg_worker.py')
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(worker), stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={'PYTHONDONTWRITEBYTECODE': '1'}, limit=MAX_BYTES,
    )
    try:
        async with asyncio.timeout(timeout_s):
            process.stdin.write(json.dumps(dict(query=query, timeout_s=timeout_s)).encode())
            await process.stdin.drain()
            process.stdin.close()
            raw = bytearray()
            while chunk := await process.stdout.read(8192):
                raw.extend(chunk)
                if len(raw) > MAX_BYTES:
                    raise ProviderError()
            await process.wait()
            if process.returncode != 0:
                raise ProviderError()
            return json.loads(raw)
    except TimeoutError:
        raise
    except (ValueError, OSError):
        raise ProviderError() from None
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()


class DuckDuckGoProvider:
    name = 'duckduckgo'
    available = True

    def __init__(self, settings, *, runner=run_worker, sleep=asyncio.sleep):
        self.settings = dict(settings)
        self.runner, self.sleep = runner, sleep
        if (type(settings.get('timeout_s')) is not int or not 1 <= settings['timeout_s'] <= 10
                or type(settings.get('max_attempts')) is not int or not 1 <= settings['max_attempts'] <= 2
                or type(settings.get('backoff_s')) is not int or not 1 <= settings['backoff_s'] <= 5
                or settings.get('call_credits') != 0 or settings.get('campaign_credits') != 0):
            raise ValueError('Invalid DuckDuckGo policy')

    async def search(self, query, *, deadline):
        validate_query(query)
        if query['start_date'] is not None:
            raise ValueError('DuckDuckGo does not support this publication-date filter')
        for attempt in range(self.settings['max_attempts']):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Web search timed out.')
            async with asyncio.timeout(remaining):
                payload = await self.runner(query, timeout_s=min(self.settings['timeout_s'], remaining))
            if not isinstance(payload, dict):
                raise ProviderError()
            if payload.get('status') == 'ok':
                rows = payload.get('results')
                if not isinstance(rows, list) or len(json.dumps(rows).encode()) > MAX_BYTES:
                    raise ProviderError()
                mapped = [dict(url=r.get('href'), title=r.get('title'), content=r.get('body', ''))
                          if isinstance(r, dict) else None for r in rows]
                result = normalize(dict(results=mapped, usage=dict(credits=0)))
                # Domain preference is ordering, not a claim of source quality.
                domains = query['preferred_domains']
                result['leads'].sort(key=lambda lead: not any(
                    lead['publisher'] == d or lead['publisher'].endswith('.'+d) for d in domains))
                return result
            if payload.get('status') == 'timeout':
                raise TimeoutError('Web search timed out.')
            if payload.get('status') not in ('error', 'rate_limited'):
                raise ProviderError()
            if attempt + 1 == self.settings['max_attempts']:
                raise ProviderError()
            delay = self.settings['backoff_s'] * 2**attempt
            if deadline - time.monotonic() <= delay:
                raise TimeoutError('Web search timed out.')
            await self.sleep(delay)
        raise ProviderError()
