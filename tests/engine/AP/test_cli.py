import json
from railway_engine.cli import main
from .fixtures import ask, TERRITORIES

def test_cli_rejects_duplicate_keys_before_database(tmp_path, monkeypatch, capsys):
    from railway_engine.ask import cli
    def forbidden(*args): raise AssertionError('Malformed input must not open database')
    monkeypatch.setattr(cli.psycopg,'connect',forbidden)
    path=tmp_path/'ask.json'
    value=json.dumps(ask())
    path.write_text(value[:-1]+',"schema":"ask/2"}')
    assert main(['ask','run',str(path),'--database-url','test']) == 2

def test_cli_rejects_unverified_heard_provenance(tmp_path, monkeypatch, capsys):
    from railway_engine.ask import cli
    from .fixtures import snapshot
    from contextlib import contextmanager
    class DB:
        def execute(self,*args): return None
    @contextmanager
    def connect(*args): yield DB()
    monkeypatch.setattr(cli.psycopg,'connect',connect)
    monkeypatch.setattr(cli,'read_snapshot',lambda db:snapshot())
    path=tmp_path/'ask.json'; path.write_text(json.dumps(ask()))
    territories=tmp_path/'territories.json'; territories.write_text(json.dumps(TERRITORIES))
    assert main(['ask','run',str(path),'--database-url','test','--territories',str(territories)]) == 2
    assert 'P-ENT-1' in capsys.readouterr().err

def test_cli_real_database_read_and_execution(db, tmp_path, capsys):
    from psycopg.conninfo import make_conninfo
    a=ask(2)
    a.update(geos=[{'id':'AT','from':{'heard':'AT'}}],geo_set=None,highlight=[])
    a['period']={'from':'2014','to':'2014','origin':{'heard':'2014'}}
    a['steps']=[{'op':'select_point','period':'2014'}]
    a['outputs']=[{'show':'step','step':0}]
    path=tmp_path/'ask.json'; path.write_text(json.dumps(a))
    territories=tmp_path/'territories.json'; territories.write_text(json.dumps(TERRITORIES))
    url=make_conninfo(host=db.info.host,port=db.info.port,user=db.info.user,dbname=db.info.dbname)
    assert main(['ask','run',str(path),'--question','rail passenger kilometres AT 2014',
                 '--database-url',url,'--territories',str(territories)]) == 0
    result=json.loads(capsys.readouterr().out)
    assert result['citations'] and result['claims'] and result['sources'][0]['table']

# Existing publisher-fixture database, independently owned and cleaned by helper.
from tests.engine.TE.conftest import db
