"""VW bridge for P's Python lane runner; no shared runner/manifest edits."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_widget_web_contracts():
    files = sorted((ROOT / "web/src/widgets/__tests__").glob("*.test.tsx"))
    assert files, "VW browser contract tests missing"
    subprocess.run(
        [
            "node",
            "--import",
            "./web/node_modules/tsx/dist/loader.mjs",
            "--test",
            *map(str, files),
        ],
        cwd=ROOT,
        check=True,
    )


def test_widget_types():
    files = sorted((ROOT / "web/src/widgets").rglob("*.ts")) + sorted(
        (ROOT / "web/src/widgets").rglob("*.tsx")
    )
    assert files, "VW typed modules missing"
    subprocess.run(
        [
            "./node_modules/.bin/tsc",
            "--noEmit",
            "--strict",
            "--skipLibCheck",
            "--esModuleInterop",
            "--jsx",
            "react-jsx",
            "--module",
            "esnext",
            "--moduleResolution",
            "bundler",
            "--target",
            "es2022",
            "--lib",
            "es2022,dom,dom.iterable",
            "--types",
            "node,react,react-dom",
            "src/design/css.d.ts",
            *map(str, files),
        ],
        cwd=ROOT / "web",
        check=True,
    )
