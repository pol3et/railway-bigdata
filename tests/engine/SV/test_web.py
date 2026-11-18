"""SV's component tests and strict typing, discovered by the existing lane runner."""
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[3]


def test_source_viewer_web():
    subprocess.run(['node','--import','./web/node_modules/tsx/dist/loader.mjs','--test','web/src/evidence/source-window.test.tsx'],cwd=ROOT,check=True)


def test_source_viewer_types():
    subprocess.run(['./node_modules/.bin/tsc','--noEmit','--strict','--skipLibCheck','--esModuleInterop','--jsx','react-jsx',
        '--module','esnext','--moduleResolution','bundler','--target','es2022','--lib','es2022,dom,dom.iterable',
        '--types','node,react,react-dom','src/design/css.d.ts','src/evidence/SourceWindow.tsx','src/evidence/source-window.test.tsx',
        'src/evidence/EvidencePanel.tsx','src/stream/services.ts','src/stream/types.ts'],cwd=ROOT/'web',check=True)
