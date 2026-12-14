"""Republish captured public input cells into a disposable test database."""
from hashlib import sha256
import json

from psycopg.types.json import Jsonb
from db.tests.TC.conftest import Factory


def publish_recorded_cells(db, case):
    factory=Factory(db)
    groups={}
    for row in case['cells']:
        frequency=row['frequency'] or ('A' if len(row['period_key'])==4 else 'Q')
        groups.setdefault((row['dataset'],frequency,row['unit_code']),{})[(row['geo'],row['period_key'])]=row
    for (dataset,frequency,unit),rows in groups.items():
        factory.dataset,factory.source=db.execute('SELECT id,source_id FROM core.dataset WHERE publisher_code=%s',(dataset,)).fetchone()
        series={}
        for geo,_ in rows:
            if geo in series: continue
            dimensions=dict(geo=geo,freq=frequency,unit=unit)
            found=db.execute('SELECT id FROM stats.series WHERE dataset_id=%s AND dimensions @> %s AND frequency=%s',
                (factory.dataset,Jsonb(dimensions),frequency)).fetchone()
            series[geo]=found[0] if found else db.execute('INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES(%s,%s,%s,%s) RETURNING id',
                (factory.dataset,'QA.REPLAY.'+geo+'.'+frequency+'.'+unit,Jsonb(dimensions),unit)).fetchone()[0]
        # Stream admission freezes the database clock. A faster host clock can
        # otherwise put these recorded cells beyond that cut and hide them.
        capture=factory.capture(db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat())
        edition,evidence,_=factory.edition(capture=capture)
        reading=factory.reading(edition)
        observations=[]
        for (geo,period),row in rows.items():
            factory.series=series[geo]
            selector={'selector_type':'json_pointer','pointer':'/recorded/'+case['id']+'/'+geo+'/'+period}
            cell_evidence=db.execute("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
                VALUES(%s,'json_pointer',%s,%s,'original_bytes','full','native_verified') RETURNING id""",
                (capture[2],Jsonb(selector),sha256(json.dumps(selector,sort_keys=True).encode()).hexdigest())).fetchone()[0]
            observations.append(factory.obs(cell_evidence,row['value'],period=period) | dict(
                value_status=row['value_status'] or ('observed' if row['value'] is not None else None),
                missing_reason=row['missing_reason'],flags=row['flags'] or [],cell_flags=row['cell_flags'] or []))
        factory.publish(reading,observations=observations,scope_evidence_id=str(evidence))
