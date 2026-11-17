"""Published synthetic values with independent expected results for port proofs."""
from datetime import UTC, datetime
import json
from hashlib import sha256
from pathlib import Path

from psycopg.types.json import Jsonb
from db.tests.TC.conftest import Factory


def publish_demo_cells(db, *, rank=True):
    f = Factory(db)
    metric = 'rail.passenger_km' if rank else 'rail.passengers'
    binding = db.execute("""SELECT to_jsonb(b) FROM catalog.metric_binding b JOIN catalog.metric m ON m.id=b.metric_id
        WHERE m.metric_key=%s AND b.status='accepted' AND b.frequency='A'
        AND b.binding_key LIKE 'eurostat.%%' LIMIT 1""", (metric,)).fetchone()[0]
    f.dataset = binding['dataset_id']
    f.source = db.execute('SELECT source_id FROM core.dataset WHERE id=%s', (f.dataset,)).fetchone()[0]
    geographies = json.loads((Path(__file__).resolve().parents[3]/'config/catalogue/geographies.json').read_text())['geographies']
    geos = [g['code'] for g in geographies if g.get('iso') and g['code'] not in ('MD','UA')] if rank else ['AT','HU']
    years = ['2025'] if rank else [str(y) for y in range(2010,2016)]
    series = {}
    for geo in geos:
        dimensions = binding['native_filter'] | {binding['dimension_map']['geo']:geo, 'freq':'A'}
        found = db.execute('SELECT id FROM stats.series WHERE dataset_id=%s AND dimensions @> %s AND frequency=%s',
                           (f.dataset, Jsonb(dimensions), 'A')).fetchall()
        if not found:
            unit = db.execute('SELECT unit_code FROM catalog.column_semantics WHERE id=%s', (binding['semantics_id'],)).fetchone()[0]
            found = [db.execute("""INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code)
                VALUES(%s,%s,%s,%s) RETURNING id""", (f.dataset, 'PORTS.'+geo, Jsonb(dimensions), unit)).fetchone()]
        assert len(found) == 1
        series[geo] = found[0][0]
    capture = f.capture(datetime.now(UTC).isoformat())
    edition, _, _ = f.edition(capture=capture, complete='complete_scoped',
        scope={'series_ids':[str(s) for s in series.values()], 'period_keys':years})
    evidence = db.execute("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
        VALUES(%s,'json_pointer','{"selector_type":"json_pointer","pointer":"/synthetic-port-cells"}',
        repeat('3',64),'original_bytes','full','native_verified') RETURNING id""", (capture[2],)).fetchone()[0]
    reading = f.reading(edition)
    rows = []
    for i,geo in enumerate(geos):
        f.series = series[geo]
        for year in years:
            if rank and geo in ('BE','ME','UK') or not rank and geo == 'HU' and year == '2015':
                continue
            value = str(100+i if rank else 100+int(year)-2010)
            selector = dict(selector_type='json_pointer', pointer='/cells/'+geo+'/'+year)
            cell_evidence = db.execute("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
                VALUES(%s,'json_pointer',%s,%s,'original_bytes','full','native_verified') RETURNING id""",
                (capture[2], Jsonb(selector), sha256(json.dumps(selector,sort_keys=True).encode()).hexdigest())).fetchone()[0]
            rows.append(f.obs(cell_evidence, value, period=year))
    f.publish(reading, observations=rows, scope_evidence_id=str(evidence))
    return dict(metric=metric, geos=geos, cells=len(rows), reading_id=str(reading))


def publish_revision(db, geo='AT', period='2014', value='777777'):
    f = Factory(db)
    f.source, f.dataset, f.series = db.execute("""SELECT d.source_id,s.dataset_id,s.id FROM stats.series s
        JOIN core.dataset d ON d.id=s.dataset_id WHERE d.publisher_code='rail_pa_total'
        AND s.dimensions @> %s AND s.frequency='A' LIMIT 1""", (Jsonb({'geo':geo,'unit':'MIO_PKM'}),)).fetchone()
    capture = f.capture(datetime.now(UTC).isoformat())
    edition, evidence, _ = f.edition(capture=capture)
    reading = f.reading(edition)
    f.publish(reading, observations=[f.obs(evidence, value, period=period)])
    return str(reading)
