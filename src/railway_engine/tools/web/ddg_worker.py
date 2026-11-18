"""One headless DuckDuckGo attempt. Stdio carries no credential or source body."""
import json
import sys


def search_once(query, timeout_s, *, factory=None):
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException
    try:
        client = (factory or DDGS)(timeout=timeout_s, verify=True)
        # The pinned ddgs API does not expose redirect policy. Inspect its cached
        # engine before text() so even an upstream fallback fails closed; only
        # this fixed search endpoint may be contacted, never a result URL.
        engines = client._get_engines('text', 'duckduckgo')
        if (len(engines) != 1 or engines[0].name != 'duckduckgo'
                or engines[0].search_url != 'https://html.duckduckgo.com/html/'):
            return dict(status='error')
        engines[0].http_client.client.follow_redirects = False
        results = client.text(query['query'], backend='duckduckgo', max_results=5,
                              page=1, region='wt-wt', safesearch='moderate')
        return dict(status='ok', results=results)
    except TimeoutException:
        return dict(status='timeout')
    except RatelimitException:
        return dict(status='rate_limited')
    except DDGSException:
        # Upstream may wrap rate limiting or an empty response in DDGSException.
        # An ambiguous failure is never evidence that no relevant page exists.
        return dict(status='error')


def main():
    try:
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise ValueError('Input limit')
        request = json.loads(raw)
        result = search_once(request['query'], request['timeout_s'])
        encoded = json.dumps(result)
        if len(encoded.encode()) > 256 * 1024:
            raise ValueError('Output limit')
        print(encoded)
    except Exception:
        print(json.dumps(dict(status='error')))


if __name__ == '__main__':
    main()
