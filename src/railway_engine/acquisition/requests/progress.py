"""Metadata-only progress for the exact capture selected by a fetch receipt."""

MESSAGES = {
    'ROBOTS_DENIED': 'The publisher does not give permission to fetch this source.',
    'ROBOTS_UNAVAILABLE': 'The publisher’s fetch permissions could not be checked.',
    'RIGHTS_DENIED': 'The publisher does not give permission to store this source.',
    'RIGHTS_REFUSED': 'The publisher does not give permission to store this source.',
    'QUOTA_EXCEEDED': 'The fetch limit has been reached. No new fetch was started.',
    'CANCELLED': 'Fetching this source was cancelled.',
    'TIMEOUT': 'The source took too long to respond.',
    'GONE': 'The publisher has removed this source.',
    'NOT_FOUND': 'The publisher could not find this source.',
    'HTTP_NOT_FOUND': 'The publisher could not find this source.',
    'TOO_LARGE': 'This source is larger than the supported download size.',
    'NO_READABLE_TEXT': 'The source was stored, but no readable text was found.',
    'PARSE_FAILED': 'The source was stored, but the document could not be read.',
    'PRIVATE_ADDRESS': 'This source is outside the permitted public network.',
    'RATE_LIMITED': 'The publisher limited requests. Fetching could not finish.',
    'NETWORK_ERROR': 'The publisher could not be reached.',
    'DNS_FAILED': 'The publisher’s network address could not be resolved.',
    'HOST_BLOCKED': 'The publisher refused access to this source.',
    'HOST_PAUSED': 'Requests to this publisher are paused after earlier refusals.',
    'HOST_BUSY': 'The publisher’s request limit prevented this fetch from finishing.',
    'HTTP_SERVER_ERROR': 'The publisher returned a server error.',
    'UNSUPPORTED_TYPE': 'The publisher returned an unsupported file type.',
    'UNSUPPORTED_ENCODING': 'The publisher returned an unsupported download encoding.',
    'TRUNCATED_BODY': 'The publisher’s download ended before the source was complete.',
    'REDIRECT_LIMIT': 'The source redirected too many times.',
    'INVALID_URL': 'The saved source address is not a permitted public URL.',
    'INVALID_REFERENCE': 'The saved source address does not match its publisher.',
    'RUN_MISSING': 'The saved fetch job is unavailable.',
    'CAPTURE_MISSING': 'The stored capture could not be verified.',
    'PUBLICATION_UNAVAILABLE': 'The source was stored, but its published reading is unavailable.',
}


def failed(result, code):
    # Worker errors may contain untrusted provider details. Only known static
    # codes and messages cross the browser boundary.
    code = str(code or '').upper()
    if code not in MESSAGES:
        code = 'FETCH_FAILED'
    return dict(result, state='failed', terminal=True, retry_after_ms=None,
                error_code=code, message=MESSAGES.get(code, 'The source could not be fetched.'))


def read_progress(db, request, context):
    result = dict(state='queued', terminal=False, message='Queued to fetch this source.',
                  error_code=None, retry_after_ms=2000, artifact_sha=None,
                  document_id=None, reading_id=None)
    if request['refusal_code']:
        return failed(result, request['refusal_code'])
    captures = db.execute('''SELECT * FROM ops.run WHERE workspace_id=%s AND root_run_id=%s
        AND processor_key='acq.fetch@2' ORDER BY queued_at,id''',
        (context.workspace_id,request['root_run_id'])).fetchall()
    if not captures:
        return failed(result,'RUN_MISSING')
    captured = next((r for r in reversed(captures) if r['status']=='succeeded'),None)
    if captured is None:
        latest = captures[-1]
        if latest['status'] in ('failed','cancelled') and latest['final']:
            return failed(result,latest['error_code'] or latest['status'])
        if latest['status']=='running':
            return dict(result,state='fetching',message='Fetching the source from its publisher.')
        return result
    data = captured['result'] or {}
    if data.get('kind')=='gone':
        return failed(result,'GONE')
    capture = db.execute('''SELECT f.id,f.captured_at,f.artifact_sha FROM raw.fetch f
        WHERE f.id=%s AND f.run_id=%s AND f.source_id=%s AND f.request_key=%s
        AND f.artifact_sha=%s AND f.outcome<>'failed' ''',
        (data.get('fetch_id'),captured['id'],captured['payload']['source_id'],
         captured['payload']['item']['item_key'],data.get('artifact_sha'))).fetchone()
    if capture is None:
        return failed(result,'CAPTURE_MISSING')
    result.update(state='stored',artifact_sha=capture['artifact_sha'],message='Stored; reading the document.')
    # An unchanged/304 capture can belong to an earlier canonical edition.
    # Only the database's source/request/bytes-checked occurrence link proves
    # that association; matching an artifact hash alone does not.
    editions = db.execute('''SELECT e.id,e.captured_at FROM core.edition e
        WHERE e.first_fetch_id=%s OR EXISTS(SELECT FROM core.edition_capture ec
            WHERE ec.edition_id=e.id AND ec.fetch_id=%s)''', (capture['id'],capture['id'])).fetchall()
    # Include a deduplicated child outside this root only if its complete parse
    # identity (capture time, bytes, URL, workspace, conversation) matches.
    parses = db.execute('''SELECT * FROM ops.run WHERE workspace_id=%s
        AND conversation_id IS NOT DISTINCT FROM %s AND processor_key='doc.parse_on_request@2'
        AND payload->>'artifact_sha256'=%s AND (payload->>'captured_at')::timestamptz=ANY(%s::timestamptz[])
        AND payload->>'source_url'=%s ORDER BY queued_at,id''',
        (context.workspace_id,context.conversation_id,capture['artifact_sha'],[e['captured_at'] for e in editions],
         captured['payload']['item']['url'])).fetchall()
    if not parses:
        return dict(result,terminal=True,retry_after_ms=None,
                    message='Stored. A supported document parser is not available for this source.')
    latest = parses[-1]
    if latest['status'] in ('failed','cancelled') and latest['final']:
        return failed(result,latest['error_code'] or ('CANCELLED' if latest['status']=='cancelled' else 'PARSE_FAILED'))
    parsed = latest['result'] or {}
    if parsed.get('status')=='failed':
        return failed(result,'NO_READABLE_TEXT' if 'NO_READABLE_TEXT' in parsed.get('flags',[]) else 'PARSE_FAILED')
    if latest['status']!='succeeded':
        return result
    # A hash alone never proves that this acquisition has a published reading.
    doc = db.execute('''SELECT d.id,c.id AS reading_id,p.status,
        doc.has_readable_passages(c.id,d.id) AS has_text
        FROM core.edition e JOIN doc.document d ON d.edition_id=e.id
        JOIN core.reading c ON c.edition_id=e.id JOIN doc.parse_run p ON p.reading_id=c.id
        WHERE e.id=ANY(%s::uuid[]) AND d.artifact_sha=%s AND c.id=%s
        AND c.role='primary' AND c.status='published' AND p.status IN ('text_ready','published')
        AND d.retention<>'metadata_only' AND d.display<>'link_only' ''',
        ([e['id'] for e in editions],capture['artifact_sha'],parsed.get('parse_run_id'))).fetchone()
    if doc is None:
        return failed(result,'PUBLICATION_UNAVAILABLE')
    if not doc['has_text']:
        return failed(result,'NO_READABLE_TEXT')
    pages = latest['payload'].get('pages')
    return dict(result,state='parsed',terminal=True,retry_after_ms=None,
                document_id=str(doc['id']),reading_id=str(doc['reading_id']),
                message='The requested pages have been read; coverage is partial.' if pages else 'Stored and read. Ask again to use a fresh snapshot.')
