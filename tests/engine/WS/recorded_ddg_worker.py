"""Test-only network double inside the real headless worker process."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))
from ddgs.engines.duckduckgo import Duckduckgo
from ddgs.results import TextResult
from railway_engine.tools.web.ddg_worker import main


def network(engine,query,**kwargs):
    assert engine.http_client.client.follow_redirects is False
    assert kwargs['page']==1
    return [TextResult(title='Transport report',href='https://www.ksh.hu/stadat_files/sza/en/sza0016.html',body='Recorded reference only')]


if __name__=='__main__':
    Duckduckgo.search=network
    main()
