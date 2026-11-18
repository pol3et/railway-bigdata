"""One bounded Tavily REST request; response text is untrusted display data."""
import asyncio
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
import ipaddress
import json
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx

from railway_engine.calculations.contracts import validator


def public_url(value):
    if not isinstance(value,str) or not 1<=len(value)<=2048 or any(ord(c)<33 for c in value) or '\\' in value:
        raise ValueError('Invalid URL')
    parts=urlsplit(value)
    if parts.scheme not in ('https','http') or not parts.hostname or parts.username or parts.password or parts.port not in (None,80,443):
        raise ValueError('Invalid URL')
    host=parts.hostname.encode('idna').decode().lower().rstrip('.')
    try:
        if not ipaddress.ip_address(host).is_global:raise ValueError('Private address')
    except ValueError:
        if host.replace('.','').isdigit() or ':' in host:raise ValueError('Private address') from None
        if '.' not in host or host.endswith(('.localhost','.local','.internal','.test','.invalid')) or host=='localhost':
            raise ValueError('Private address') from None
    if any(not label or len(label)>63 or label.startswith('-') or label.endswith('-') or
           any(not (c.isalnum() or c=='-') for c in label) for label in host.split('.')):
        raise ValueError('Invalid host')
    return urlunsplit((parts.scheme,host,parts.path or '/',parts.query,'')),host


def validate_query(query):
    try:
        validator('tools/web_search.model.schema.json').validate(query)
        if not query['query'].strip():raise ValueError('Empty query')
        for domain in query['preferred_domains']:
            _,host=public_url('https://'+domain)
            if host!=domain:raise ValueError('Invalid domain')
        start,end=query['start_date'],query['end_date']
        if (start is None)!=(end is None):raise ValueError('Both dates are required')
        if start is not None and date.fromisoformat(start)>date.fromisoformat(end):raise ValueError('Date order')
    except Exception as exc:
        raise ValueError('Invalid web query') from exc
    return query


class ProviderError(Exception):
    def __init__(self):super().__init__('Web search provider unavailable.')


def normalize(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get('results'),list):raise ProviderError()
    credits=payload.get('usage',{}).get('credits') if isinstance(payload.get('usage',{}),dict) else None
    if type(credits) is not int or credits<0:credits=None
    leads=[];seen=set();rejected=0;now=datetime.now(UTC).isoformat().replace('+00:00','Z')
    for row in payload['results']:
        try:
            if not isinstance(row,dict):raise ValueError('Invalid row')
            url,publisher=public_url(row.get('url'))
            title=row.get('title');snippet=row.get('content','')
            if not isinstance(title,str) or not 1<=len(title)<=300 or not isinstance(snippet,str) or len(snippet)>1000:
                raise ValueError('Invalid text')
            if url in seen or len(leads)>=5:raise ValueError('Duplicate or excess lead')
            published=None
            if isinstance(row.get('published_date'),str):
                try:
                    try:stamp=datetime.fromisoformat(row['published_date'].replace('Z','+00:00'))
                    except ValueError:stamp=parsedate_to_datetime(row['published_date'])
                    published=stamp.replace(tzinfo=stamp.tzinfo or UTC).astimezone(UTC).isoformat().replace('+00:00','Z')
                except (ValueError,TypeError,OverflowError):pass
            lead=dict(lead_id=str(uuid4()),url=url,title=title,publisher=publisher,published_at=published,
                date_basis='provider_estimate' if published else 'unknown',retrieved_at=now,snippet=snippet,untrusted=True)
            validator('schema/web-search.schema.json#/$defs/Lead').validate(lead)
            leads.append(lead);seen.add(url)
        except Exception:rejected+=1
    request_id=payload.get('request_id')
    return dict(leads=leads,reported_credits=credits,provider_result_count=len(payload['results']),rejected_count=rejected,
        provider_request_id=request_id if isinstance(request_id,str) and len(request_id)<=200 else None)


class TavilyProvider:
    name = 'tavily'
    def __init__(self,key,*,client=None):
        self._key=key
        self.client=client or httpx.AsyncClient(timeout=httpx.Timeout(10,connect=3,pool=3),follow_redirects=False,trust_env=False)

    @property
    def available(self):return bool(self._key)

    async def search(self,query,*,deadline):
        validate_query(query)
        if not self.available:raise ValueError('Search key unavailable')
        body=dict(query=query['query'],include_domains=query['preferred_domains'],include_domains_mode='prefer',
            topic='general',search_depth='advanced',max_results=5,chunks_per_source=1,auto_parameters=False,
            include_answer=False,include_raw_content=False,include_images=False,include_usage=True,include_published_date=True)
        if query['start_date'] is not None:body.update(start_date=query['start_date'],end_date=query['end_date'],filter_by_published_date=True)
        try:
            async with asyncio.timeout(max(0,deadline-time.monotonic())):
                async with self.client.stream('POST','https://api.tavily.com/search',json=body,
                        headers={'Authorization':'Bearer '+self._key},follow_redirects=False) as response:
                    if response.status_code!=200:raise ProviderError()
                    raw=bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw)>256*1024:raise ProviderError()
                    return normalize(json.loads(raw))
        except (TimeoutError,httpx.TimeoutException):raise TimeoutError('Web search timed out.') from None
        except Exception:raise ProviderError() from None
