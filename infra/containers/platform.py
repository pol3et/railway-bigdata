"""Local platform operations. No business handlers or credential-file loading."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def contained(root, relative):
    part = Path(relative)
    path = (root / part).resolve()
    if part.is_absolute() or ".." in part.parts or not path.is_relative_to(root.resolve()):
        raise ValueError("path must stay inside its configured root")
    return path


def external_paths(env):
    marker = Path(env.get("RAIL_EXTERNAL_DRIVE_MARKER", "<data-drive>/README.md")).expanduser()
    if not marker.is_file():
        raise ValueError("external drive marker missing; mount the external drive before starting")
    drive = marker.resolve().parent
    paths = {}
    for key in ("RAIL_RAW_ROOT", "RAIL_MODEL_CACHE_ROOT"):
        value = env.get(key)
        if not value:
            raise ValueError(f"{key} must name an existing directory on the external drive")
        path = Path(value).expanduser().resolve()
        if not path.is_relative_to(drive) or path == drive or not path.is_dir():
            raise ValueError(f"{key} must stay on the external drive")
        paths[key] = path
    if not os.access(paths["RAIL_RAW_ROOT"], os.W_OK):
        raise ValueError("RAIL_RAW_ROOT must be writable")
    return paths


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_assets(root):
    root = Path(root)
    try:
        manifest = json.loads((root / "offline-assets.json").read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("offline-assets.json missing or invalid; provision models before startup") from exc
    models = manifest.get("models", {})
    if manifest.get("version") != 1 or not {"docling", "bge-m3"} <= set(models):
        raise ValueError("offline-assets.json must declare docling and bge-m3")
    inventoried = set()
    for name, model in models.items():
        if not re.fullmatch(r"[a-f0-9]{40}", model.get("revision", "")) or not model.get("license"):
            raise ValueError(f"offline-assets model {name} needs an immutable revision and license")
        files = model.get("files")
        if not isinstance(files, dict) or not files:
            raise ValueError(f"offline-assets model {name} has no files")
        for relative, expected in files.items():
            path = contained(root, relative)
            if not path.is_file() or not re.fullmatch(r"[a-f0-9]{64}", expected) or file_hash(path) != expected:
                raise ValueError(f"offline asset hash mismatch: {name}")
            inventoried.add(path)
    actual = {path.resolve() for path in root.rglob("*") if path.is_file()
              and path != root / "offline-assets.json"}
    if actual != inventoried:
        raise ValueError("unregistered files in offline model cache")
    return sorted(models)


def migration_files(root):
    root = Path(root)
    try:
        manifest = json.loads((root / "contracts/migrations.json").read_text())
        entries = manifest["migrations"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("empty migration manifest")
        paths = []
        for entry in entries:
            relative = entry["file"]
            if not relative.startswith("db/migrations/"):
                relative = f"db/migrations/{relative}"
            path = contained(root, relative)
            if not path.is_relative_to(root / "db/migrations") or path.suffix != ".sql" or not path.is_file():
                raise ValueError("missing or invalid migration file")
            if path in paths:
                raise ValueError("duplicate migration file")
            paths.append(path)
        return paths
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("migration manifest or listed migration unavailable/invalid; integrate C/DDL lanes") from exc


def migrate(root, url):
    """Manifest order, checksummed history, serialized and transactional per step."""
    import psycopg
    files = migration_files(root)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(727018001)")
        try:
            conn.execute("CREATE SCHEMA IF NOT EXISTS rail_migrations")
            conn.execute("CREATE TABLE IF NOT EXISTS rail_migrations.applied "
                         "(file text PRIMARY KEY, position integer UNIQUE NOT NULL, sha256 text NOT NULL, "
                         "applied_at timestamptz NOT NULL DEFAULT now())")
            known = {name: (position, digest) for name, position, digest in conn.execute(
                "SELECT file, position, sha256 FROM rail_migrations.applied").fetchall()}
            names = [p.name for p in files]
            if any(name not in names for name in known):
                raise ValueError("migration history contains files absent from manifest")
            seen_pending = False
            for position, path in enumerate(files):
                digest = file_hash(path)
                if path.name in known:
                    if seen_pending or known[path.name] != (position, digest):
                        raise ValueError("applied migration changed or manifest reordered")
                    continue
                seen_pending = True
                with conn.transaction():
                    conn.execute(path.read_text(), prepare=False)
                    conn.execute("INSERT INTO rail_migrations.applied(file,position,sha256) VALUES (%s,%s,%s)",
                                 (path.name, position, digest))
                print(f"migration applied: {path.name}")
        finally:
            conn.execute("SELECT pg_advisory_unlock(727018001)")
    print("migrations complete")


def probe_extensions(url):
    """BM25 stays disabled unless the optional full day-one probe is integrated."""
    import psycopg
    with psycopg.connect(url, autocommit=True) as conn:
        version = int(conn.execute("SHOW server_version_num").fetchone()[0])
        if not 180000 <= version < 190000:
            raise ValueError("Postgres 18 required")
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("SELECT '[1,2,3]'::vector <-> '[1,2,3]'::vector")
        conn.execute("SELECT uuidv7()")
        optional = conn.execute("SELECT EXISTS(SELECT 1 FROM pg_available_extensions WHERE name='pg_textsearch')").fetchone()[0]
    result = {"postgres_major": 18, "vector": "pass", "uuidv7": "pass",
              "pg_textsearch": "not_qualified" if optional else "unavailable",
              "keyword_engine": "builtin", "bm25_probe": "fail"}
    print(json.dumps(result, sort_keys=True))
    return result


def check_commands(lane, root):
    if not re.fullmatch(r"[A-Z]{1,2}", lane):
        raise ValueError("lane must be its uppercase identifier")
    commands = [[sys.executable, "-m", "pytest", f"tests/engine/{lane}"]]
    sql = Path(root) / "db/tests" / lane
    if sql.is_dir() and any(sql.glob("*.sql")):
        commands.append([sys.executable, str(Path(root) / "infra/containers/platform.py"), "sql-tests", lane])
    return commands


def compose_command():
    # Explicit empty env file: never discover a repository .env.
    return ["docker", "compose", "--env-file", os.devnull, "-f", str(ROOT / "compose.yaml")]


def dev():
    paths = external_paths(os.environ)
    verify_assets(paths["RAIL_MODEL_CACHE_ROOT"])
    migration_files(ROOT)
    required = ("RAIL_POSTGRES_PASSWORD", "RAIL_MIGRATOR_DATABASE_URL", "RAIL_JOB_DATABASE_URL",
                "RAIL_EVIDENCE_DATABASE_URL", "RAIL_WORKSPACE_DATABASE_URL", "RAIL_API_DATABASE_URL",
                "RAIL_ADMIN_RO_DATABASE_URL")
    for name in required:
        if not os.environ.get(name):
            raise ValueError(f"{name} must be supplied through the environment")
    env = {**os.environ, **{k: str(v) for k, v in paths.items()}}
    # Migrations/probe are one-shots, so do not pass them to `up --wait`.
    command = compose_command()
    subprocess.run([*command, "up", "--build", "--wait", "--wait-timeout", "120", "database"], env=env, check=True)
    subprocess.run([*command, "run", "--rm", "--build", "extension-probe"], env=env, check=True)
    subprocess.run([*command, "run", "--rm", "--build", "migrate"], env=env, check=True)
    services = ["rail-evidence", "rail-workspace", "worker-net", "worker-cpu", "worker-doc", "worker-embed",
                "worker-model", "worker-matcher", "worker-judge", "worker-triage", "worker-prelabel", "reaper",
                "api", "web", "admin"]
    subprocess.run([*command, "up", "--build", "--wait", "--wait-timeout", "180", *services], env=env, check=True)
    print("required services healthy; migrations complete")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Platform checks and local startup")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("dev")
    checks = sub.add_parser("check", help="run only the named lane's tests")
    checks.add_argument("lane")
    checks.add_argument("args", nargs=argparse.REMAINDER)
    sub.add_parser("migrate")
    sub.add_parser("probe")
    assets = sub.add_parser("assets")
    assets.add_argument("root", type=Path)
    sql = sub.add_parser("sql-tests")
    sql.add_argument("lane")
    args = parser.parse_args(argv)
    try:
        if args.action == "dev":
            dev()
        elif args.action == "assets":
            print("offline assets verified: " + ", ".join(verify_assets(args.root)))
        elif args.action == "check":
            for command in check_commands(args.lane, ROOT):
                subprocess.run(command + (args.args if "pytest" in command else []), cwd=ROOT, check=True)
        elif args.action in ("migrate", "probe"):
            url = os.environ.get("RAIL_MIGRATOR_DATABASE_URL")
            if not url:
                raise ValueError("RAIL_MIGRATOR_DATABASE_URL required")
            if args.action == "migrate":
                migrate(ROOT, url)
            else:
                probe_extensions(url)
        elif args.action == "sql-tests":
            import psycopg
            if not re.fullmatch(r"[A-Z]{1,2}", args.lane):
                raise ValueError("invalid lane")
            url = os.environ.get("RAIL_TEST_DATABASE_URL")
            if not url:
                raise ValueError("RAIL_TEST_DATABASE_URL required for SQL tests")
            with psycopg.connect(url) as conn:
                for path in sorted((ROOT / "db/tests" / args.lane).glob("*.sql")):
                    conn.execute(path.read_text(), prepare=False)
                    print(f"SQL passed: {path.name}")
                conn.rollback()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print("platform subprocess failed", file=sys.stderr)
        return exc.returncode
    except Exception:
        # Driver exceptions can contain connection strings or SQL literals.
        print("platform operation failed; inspect the component locally without exposing credentials", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
