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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.containers.environment import lock, run, validate_lane


def resolve_images(root, manifest, lane):
    # Lazy import: image_sets also uses the asset validators in this module.
    from infra.containers.image_sets import resolve_images as resolve
    return resolve(root, manifest, lane)


def contained(root, relative):
    part = Path(relative)
    path = (root / part).resolve()
    if part.is_absolute() or ".." in part.parts or not path.is_relative_to(root.resolve()):
        raise ValueError("path must stay inside its configured root")
    return path


def external_paths(env):
    marker = Path(env.get("RAIL_EXTERNAL_DRIVE_MARKER") or Path(env.get("RAIL_DATA_ROOT") or "~/railway-data") / "README.md").expanduser()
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


class MissingMigration(ValueError):
    """A reserved migration has not landed; startup must stop before Docker."""


def migration_files(root, *, owners=None):
    root = Path(root)
    try:
        manifest = json.loads((root / "contracts/migrations.json").read_text())
        entries = manifest["migrations"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("empty migration manifest")
        # Disposable component tests select a dependency-closed set explicitly.
        # Startup always uses the complete manifest and fails on missing files.
        if owners is not None:
            if not owners or not set(owners) <= {entry["owner"] for entry in entries}:
                raise ValueError("unknown or empty migration owner selection")
            entries = [entry for entry in entries if entry["owner"] in owners]
        paths = []
        for entry in entries:
            relative = entry["file"]
            if not relative.startswith("db/migrations/"):
                relative = f"db/migrations/{relative}"
            path = contained(root, relative)
            if not path.is_relative_to(root / "db/migrations") or path.suffix != ".sql":
                raise ValueError("invalid migration file")
            if not path.is_file():
                raise MissingMigration(f"missing reserved migration: lane {entry.get('owner', 'unknown')} "
                                       f"{relative}; full startup requires the complete manifest")
            if path in paths:
                raise ValueError("duplicate migration file")
            paths.append(path)
        return paths
    except MissingMigration:
        raise
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("migration manifest or listed migration unavailable/invalid; integrate C/DDL lanes") from exc


def migrate(root, url, *, owners=None):
    """Manifest order, checksummed history, serialized and transactional per step."""
    import psycopg
    import sqlparse
    files = migration_files(root, owners=owners)
    steps = []
    transaction_words = {"BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT", "PREPARE", "SAVEPOINT", "RELEASE"}
    for path in files:
        content = path.read_bytes()
        text = content.decode("utf-8")
        for statement in sqlparse.parse(text):
            first = statement.token_first(skip_ws=True, skip_cm=True)
            if first and first.value.upper().split()[0] in transaction_words:
                raise ValueError("migration transaction control belongs to the runner")
        steps.append((path, hashlib.sha256(content).hexdigest(), text))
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
            # Validate the whole applied prefix before executing any pending SQL.
            for position, (path, digest, _) in enumerate(steps):
                if position < len(known) and known.get(path.name) != (position, digest):
                    raise ValueError("applied migration changed or manifest reordered")
            for position, (path, digest, text) in enumerate(steps):
                if path.name in known:
                    continue
                with conn.transaction():
                    conn.execute(text, prepare=False)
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


def check_scopes(root):
    """Discover runnable scopes from both test trees, including the U frontend."""
    root = Path(root)
    candidates = {path.name for tree in ("tests/engine", "db/tests")
                  for path in (root / tree).glob("*")
                  if path.is_dir() and re.fullmatch(r"[A-Z]{1,2}", path.name)}
    if (root / "web/package.json").is_file():
        candidates.add("U")
    result = []
    for lane in sorted(candidates):
        try:
            check_commands(lane, root)
        except ValueError:
            continue
        result.append(lane)
    return result


def check_commands(lane, root):
    if not re.fullmatch(r"[A-Z]{1,2}", lane):
        raise ValueError("lane must be its uppercase identifier")
    if lane == "U" and (Path(root) / "web/package.json").is_file():
        return [["npm", "--prefix", "web", "test"], ["npm", "--prefix", "web", "run", "typecheck"]]
    suites = [relative for relative in (f"tests/engine/{lane}", f"db/tests/{lane}")
              if any((Path(root) / relative).glob("test_*.py"))]
    commands = [[sys.executable, "-m", "pytest", *suites]] if suites else []
    sql = Path(root) / "db/tests" / lane
    if not suites and sql.is_dir() and any(sql.glob("*.sql")):
        commands.append([sys.executable, str(Path(root) / "infra/containers/platform_ops.py"), "sql-tests", lane])
    if not commands:
        raise ValueError(f"no checks found for lane {lane}")
    return commands


def compose_command():
    # Explicit empty env file: never discover a repository .env.
    return ["docker", "compose", "--env-file", os.devnull, "-f", str(ROOT / "compose.yaml")]


def full_dev(lane=None):
    project = system_project(lane)
    with lock('project-' + project):
        _full_dev(project, lane)


def _full_dev(project, lane):
    paths = external_paths(os.environ)
    verify_assets(paths["RAIL_MODEL_CACHE_ROOT"])
    migration_files(ROOT)
    if os.environ.get('RAIL_POSTGRES_HOST_AUTH_METHOD', 'scram-sha-256') != 'scram-sha-256':
        raise ValueError('system startup refuses trust authentication')
    required = ("RAIL_POSTGRES_PASSWORD", "RAIL_MIGRATOR_DATABASE_URL", "RAIL_JOB_DATABASE_URL",
                "RAIL_EVIDENCE_DATABASE_URL", "RAIL_WORKSPACE_DATABASE_URL", "RAIL_API_DATABASE_URL",
                "RAIL_ADMIN_RO_DATABASE_URL", "RAIL_JOB_BACKEND", "RAIL_ACQ_WORKER_DATABASE_URL",
                "RAIL_DOC_WORKER_DATABASE_URL", "RAIL_REVIEW_WORKER_DATABASE_URL")
    for name in required:
        if not os.environ.get(name):
            raise ValueError(f"{name} must be supplied through the environment")
    output = Path(os.environ.get("RAIL_OUTPUT_ROOT", ROOT / "output")).expanduser().resolve()
    evidence = output / "checkpoint/platform/extensions.json"
    env = {**os.environ, **{k: str(v) for k, v in paths.items()}, "RAIL_OUTPUT_ROOT": str(output)}
    env.update(COMPOSE_PROJECT_NAME=project, COMPOSE_PROFILES='system',
               RAIL_LIFECYCLE='lane' if lane else 'system', RAIL_LANE=lane or '')
    manifest = Path(os.environ['RAIL_IMAGES_MANIFEST']) if os.environ.get('RAIL_IMAGES_MANIFEST') else None
    env.update(resolve_images(ROOT, manifest, lane))
    # Migrations/probe are one-shots, so do not pass them to `up --wait`.
    command = [*compose_command(), "-p", project, "--profile", "system"]
    run([*command, "up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "120", "database"], env=env, timeout=150)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    try:
        probe = run([*command, "run", "--rm", "--no-deps", "--pull", "never", "extension-probe"],
                    env=env, timeout=60)
    except Exception:
        evidence.write_text(json.dumps({"vector": "fail", "keyword_engine": "builtin", "bm25_probe": "fail"}) + "\n")
        raise
    record = json.loads(probe)
    evidence.write_text(json.dumps(record, sort_keys=True) + "\n")
    if not isinstance(record, dict) or record.get("vector") != "pass":
        raise ValueError("required extension probe failed; see platform extension evidence")
    run([*command, "run", "--rm", "--no-deps", "--pull", "never", "migrate"], env=env, timeout=180)
    run([*command, "run", "--rm", "--no-deps", "--pull", "never", "jobs-setup"], env=env, timeout=60)
    services = ["worker-net-express", "worker-review", "worker-doc-express", "worker-claims", "rail-evidence", "rail-workspace", "worker-net", "worker-cpu", "worker-doc", "worker-embed",
                "worker-model", "worker-matcher", "worker-judge", "worker-triage", "worker-prelabel", "reaper",
                "api", "web", "admin"]
    run([*command, "up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "180", *services], env=env, timeout=210)
    print("required services healthy; migrations complete")


def system_project(lane):
    if lane is not None:
        validate_lane(lane)
    project = lane or os.environ.get('COMPOSE_PROJECT_NAME', 'railway-engine')
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,47}', project) or project.startswith('rail-shared'):
        raise ValueError('invalid or protected system project')
    return project


def dev(lane=None):
    from railway_engine.api.stream.bootstrap import start
    project = system_project(lane)
    changes = dict(COMPOSE_PROJECT_NAME=project, COMPOSE_PROFILES='system',
                   RAIL_LIFECYCLE='lane' if lane else 'system', RAIL_LANE=lane or '')
    options = {}
    if os.environ.get('RAIL_QUICKSTART') == '1':
        from infra.containers.quickstart import prepare, SERVICES
        changes.update(prepare(ROOT, lane))
        options = dict(overlays=[ROOT/'infra/containers/quickstart.compose.yaml'], services=SERVICES)
    previous = {key: os.environ.get(key) for key in changes}
    with lock('project-' + project):
        try:
            os.environ.update(changes)
            start(ROOT, **options)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def main(argv=None):
    parser = argparse.ArgumentParser(description="Platform checks and local startup")
    sub = parser.add_subparsers(dest="action", required=True)
    startup = sub.add_parser("dev")
    startup.add_argument("--lane")
    startup.add_argument("--full", action="store_true", help="start all workers and offline document services")
    checks = sub.add_parser("check", help="run only the named lane's tests")
    checks.add_argument("lane", nargs="?")
    checks.add_argument("--list", action="store_true", help="list all runnable test scopes")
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
            (full_dev if args.full else dev)(lane=args.lane)
        elif args.action == "assets":
            print("offline assets verified: " + ", ".join(verify_assets(args.root)))
        elif args.action == "check":
            if args.list:
                if args.lane:
                    raise ValueError("--list does not accept a lane")
                print("\n".join(check_scopes(ROOT)))
                return 0
            if not args.lane:
                raise ValueError("supply a lane or --list")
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
    except (Exception, KeyboardInterrupt):
        # Driver exceptions can contain connection strings or SQL literals.
        print("platform operation failed; inspect the component locally without exposing credentials", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    raise SystemExit(main())
