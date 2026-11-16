"""BE's Node bridge and strict compilation, invoked by scripts/check BE."""
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
def test_editing_browser_components():
    subprocess.run(['node','--import','./web/node_modules/tsx/dist/loader.mjs','--test','web/src/widgets/__tests__/editing.test.tsx'],cwd=ROOT,check=True)
def test_strict_web_types():
    subprocess.run(['npm','--prefix','web','run','typecheck'],cwd=ROOT,check=True)
