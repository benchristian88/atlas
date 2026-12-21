"""Operator-run upgrades from a verified release package; never a web action."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess

from configuration import POSTGRES_DATA, ROOT, add_runtime_configuration, compose_postgres_storage

ONBOARDING_OVERRIDE = "ATLAS_ONBOARDING_PREVIEW"
API_INSPECTION = (
    '{{.State.Status}}{{println}}'
    '{{index .Config.Labels "com.docker.compose.project"}}{{println}}'
    '{{index .Config.Labels "com.docker.compose.service"}}{{println}}'
    '{{index .Config.Labels "com.docker.compose.oneoff"}}'
)
API_OVERRIDE_PROBE = """
import json
from pathlib import Path
import sys

process = Path("/proc/1")
command = (process / "cmdline").read_bytes().split(b"\\0")
if b"app.main:app" not in command or not any(arg.rsplit(b"/", 1)[-1] == b"uvicorn" for arg in command):
    sys.exit("The packaged Atlas API is not the container's main process")
prefix = sys.argv[1].encode() + b"="
values = [entry[len(prefix):].decode() for entry in (process / "environ").read_bytes().split(b"\\0")
          if entry.startswith(prefix)]
if len(values) > 1:
    sys.exit("The API process has duplicate override entries")
print(json.dumps(values[0] if values else None))
"""
DATABASE_ENVIRONMENT = ("DATABASE_URL", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB",
                        "POSTGRES_USER", "POSTGRES_PASSWORD", "ATLAS_INSTALL_METHOD")
DATABASE_VERSION_PROBE = """
import json
import os
import sys
from sqlalchemy import create_engine
from app.config import database_url

candidate = json.load(sys.stdin)

def major():
    engine = create_engine(database_url(), connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            if connection.dialect.name != "postgresql":
                raise ValueError()
            return connection.connection.driver_connection.info.server_version // 10000
    finally:
        engine.dispose()

print(major())
for name, value in candidate.items():
    os.environ.pop(name, None)
    if value is not None:
        os.environ[name] = value
if candidate:
    print(major())
"""


def package_identity(method):
    spec = importlib.util.spec_from_file_location("atlas_release_policy", ROOT / "apps/api/app/release.py")
    policy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(policy)
    metadata = policy.load_metadata(ROOT / "apps/api/app/release.json")
    identity = json.loads((ROOT / "PACKAGE.json").read_text())
    if (metadata.get("install_method") != method or identity.get("install_method") != method
            or identity.get("version") != metadata["version"]
            or identity.get("commit_sha") != metadata["build_id"]
            or not re.fullmatch(r"[a-f0-9]{40}", metadata["build_id"] or "")):
        raise ValueError("Use the matching verified Atlas release package")
    return metadata


def protected_configuration(path, method):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o027:
            raise ValueError("Configuration must be a protected regular file (0600 or 0640)")
        if method == "systemd" and info.st_uid != 0:
            raise ValueError("Native configuration must remain owned by root")
        values = {}
        for line in stream.read().splitlines():
            if not line or line.startswith("#"):
                continue
            key, value = line.split("=", 1)
            if key in values:
                raise ValueError("Duplicate configuration keys require operator review")
            values[key] = value
    for key in ("POSTGRES_PASSWORD", "AUTH_SECRET_KEY", "ATLAS_DATA_ENCRYPTION_KEY"):
        if not values.get(key):
            raise ValueError("Existing production secrets are required; do not regenerate configuration")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", values["ATLAS_DATA_ENCRYPTION_KEY"]):
        raise ValueError("Existing data-encryption key is invalid; refusing to replace it")
    if values.get("ATLAS_INSTALL_METHOD", method) != method:
        raise ValueError("Configuration installation method does not match package")
    return values


def run(arguments, **kwargs):
    return subprocess.run(arguments, check=True, **kwargs)


def compose_output(arguments, env, **kwargs):
    return run(arguments, env=env, capture_output=True, text=True, timeout=30, **kwargs).stdout


def candidate_api_configuration(compose, env):
    try:
        config = json.loads(compose_output(compose + ["config", "--format", "json", "api"], env))
        project = config["name"]
        override = config["services"]["api"]["environment"][ONBOARDING_OVERRIDE]
        if not isinstance(project, str) or not project or not isinstance(override, str):
            raise ValueError("Invalid candidate API configuration")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        raise ValueError("Upgrade blocked before cutover: could not resolve the candidate API configuration. "
                         "Check the protected env-file and Compose project settings.") from None
    return project, override


def running_api_configuration(compose, env, project):
    try:
        identifiers = compose_output(compose + ["ps", "--all", "--quiet", "api"], env).split()
        if len(identifiers) != 1 or not re.fullmatch(r"[0-9a-f]{64}", identifiers[0]):
            raise ValueError("Expected one API container")
        identifier = identifiers[0]
        lines = compose_output(["docker", "container", "inspect", "--format", API_INSPECTION, identifier], env)
        state, owner, service, oneoff = lines.splitlines()
        if (state, owner, service, oneoff.lower()) != ("running", project, "api", "false"):
            raise ValueError("Expected one running API service")
        override = json.loads(compose_output(
            ["docker", "exec", identifier, "python", "-c", API_OVERRIDE_PROBE, ONBOARDING_OVERRIDE], env,
        ))
        if override is not None and not isinstance(override, str):
            raise ValueError("Invalid API override")
        return identifier, override
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        raise ValueError("Could not verify one running Atlas API container for the selected Compose project. "
                         "Use the existing installation's Compose project and env-file, and start its original "
                         "API with its original configuration before retrying.") from None


def docker_postgres_preflight(compose, env, api_identifier):
    try:
        config = json.loads(compose_output(compose + ["config", "--format", "json"], env))
        volume, candidate_data = compose_postgres_storage(config)
        postgres_identifier = compose_output(compose + ["ps", "--quiet", "postgres"], env).strip()
        if not re.fullmatch(r"[0-9a-f]{64}", postgres_identifier):
            raise ValueError("Expected one PostgreSQL container")
        template = '{{json .Mounts}}{{println}}{{json .HostConfig.Mounts}}'
        mounts, mount_settings = [json.loads(line) for line in compose_output(
            ["docker", "container", "inspect", "--format", template, postgres_identifier], env).splitlines()]
        mount, = (mount for mount in mounts if mount["Destination"] == POSTGRES_DATA)
        if (mount["Type"] != "volume" or mount["Name"] != volume or not mount["RW"]
                or any(other is not mount and other["Destination"].startswith(POSTGRES_DATA + "/") for other in mounts)
                or any(row["Target"] == POSTGRES_DATA and (row.get("VolumeOptions") or {}).get("Subpath")
                       for row in (mount_settings or []))):
            raise ValueError("Expected the original PostgreSQL data volume")
        running_data, version = compose_output(
            ["docker", "exec", postgres_identifier, "sh", "-ec",
             'readlink -f "$PGDATA"; cat "$PGDATA/PG_VERSION"'], env).splitlines()
        volume_major = int(version)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        raise ValueError("Upgrade blocked before cutover: could not verify the running Compose PostgreSQL "
                         "data directory or match its volume to the candidate. Start the original database "
                         "with the intended PostgreSQL 17 volume and use the same Compose override.") from None
    if running_data != candidate_data:
        raise ValueError("Upgrade blocked before cutover: the candidate PGDATA differs from the running PostgreSQL "
                         "data directory. Reuse the original PGDATA and Compose override.")
    if volume_major != 17:
        raise ValueError(f"Upgrade blocked before cutover: the Compose image requires a PostgreSQL 17 data "
                         f"directory (found {volume_major}). Preserve the volume and follow the deployment upgrade guide.")
    try:
        settings = config["services"]["api"]["environment"]
        candidate = {name: settings.get(name) for name in DATABASE_ENVIRONMENT}
        versions = compose_output(
            ["docker", "exec", "-i", api_identifier, "python", "-c", DATABASE_VERSION_PROBE],
            env, input=json.dumps(candidate),
        )
        current_major, candidate_major = map(int, versions.splitlines())
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        raise ValueError("Upgrade blocked before cutover: could not verify PostgreSQL using the running and "
                         "candidate API database settings. Check the protected configuration and database connectivity.") from None
    if min(current_major, candidate_major) < 17:
        raise ValueError(f"Upgrade blocked before cutover: Atlas requires PostgreSQL 17 or later "
                         f"(running API target {current_major}, candidate target {candidate_major}). "
                         "Follow the deployment upgrade guide to migrate the database before retrying.")
    return postgres_identifier, volume, running_data


def docker_upgrade_preflight(compose, env, shell_override=None):
    project, candidate = candidate_api_configuration(compose, env)
    try:
        identifier, current = running_api_configuration(compose, env, project)
    except ValueError as exc:
        raise ValueError(f"Upgrade blocked before cutover: {exc}") from None
    if current is not None and current != candidate:
        raise ValueError(
            f"Upgrade blocked before cutover: the running API's explicit {ONBOARDING_OVERRIDE} differs "
            f"from the candidate. Copy the exact running value into {ONBOARDING_OVERRIDE} in the retained "
            "protected env-file (use KEY= for an empty value and quote significant whitespace). "
            "Then rerun --validate-only with the original API still running."
        )
    if shell_override is not None and shell_override != candidate:
        raise ValueError(
            f"Upgrade blocked before cutover: the upgrade shell's {ONBOARDING_OVERRIDE} differs from "
            "the retained candidate. Unset it in the upgrade shell or put the intended value in "
            "the protected env-file, then rerun --validate-only."
        )
    postgres = docker_postgres_preflight(compose, env, identifier)
    return project, candidate, identifier, current, postgres


def docker_upgrade(configuration, *, validate_only=False, overrides=()):
    compose = ["docker", "compose", "--env-file", str(configuration), "-f", str(ROOT / "infra/docker/docker-compose.yml")]
    for override in overrides:
        compose.extend(["-f", str(override.resolve(strict=True))])
    # The retained file is the upgrade's source for this one operator override.
    # Preserve Compose project selection and all unrelated interpolation inputs.
    # Preserve legacy services even if the caller normally removes orphans.
    env = os.environ | {"COMPOSE_REMOVE_ORPHANS": "0"}
    shell_override = env.pop(ONBOARDING_OVERRIDE, None)
    prepared = docker_upgrade_preflight(compose, env, shell_override)
    if validate_only:
        return
    # Build before the maintenance window. Writers stop before API migration.
    run(compose + ["build", "gateway", "api", "web", "worker", "postgres",
                   "runtime", "runtime-init", "connector-bootstrap"], env=env)
    if docker_upgrade_preflight(compose, env, shell_override) != prepared:
        raise ValueError("Upgrade blocked before cutover: the API container, database storage or Guided setup configuration "
                         "changed during preparation. Verify the retained env-file and rerun the upgrade.")
    # Compose supplies build-time defaults. Persist them only after all preflight checks pass.
    add_runtime_configuration(configuration, "docker_compose")
    values = protected_configuration(configuration, "docker_compose")
    run(compose + ["stop", "gateway", "web", "worker", "api"], env=env)
    services = ["gateway", "api", "web", "worker", "postgres"]
    runtime_enabled = values.get("ATLAS_RUNTIME_ENABLED", "true").lower() not in {"false", "0", "no"}
    if not runtime_enabled:
        run(compose + ["stop", "runtime"], env=env)
    run(compose + ["up", "-d", "--wait", "--wait-timeout", "300", *services], env=env)
    project, candidate, *_ = prepared
    try:
        _, effective = running_api_configuration(compose, env, project)
        if effective != candidate:
            raise ValueError("Candidate API setting changed")
    except ValueError:
        raise ValueError(f"Could not verify the upgraded API's {ONBOARDING_OVERRIDE} against preflight. "
                         "Keep traffic closed and check the retained env-file and API container.") from None
    if runtime_enabled:
        try:
            run(compose + ["up", "-d", "--wait", "--wait-timeout", "60", "runtime"], env=env)
        except (OSError, subprocess.SubprocessError):
            print("Local runtime is unavailable; Atlas knowledge services are ready. Inspect the runtime service and Runtime page.")
    run(compose + ["exec", "-T", "api", "python", "-c",
                  "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5).close()"], env=env)


def native_upgrade_preflight(values):
    from native import DESTINATION, preflight
    if ROOT == DESTINATION or DESTINATION in ROOT.parents:
        raise ValueError("Extract the new package outside /opt/atlas")
    for name in ("apps", "infra", "vendor", "venv", "runtime-venv"):
        if (DESTINATION / name).is_symlink():
            raise ValueError("Managed installation tree must not be a symlink")
    prepared = preflight(fresh=False, values=values)
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith("PG") and key not in DATABASE_ENVIRONMENT}
    environment.update({key: values[key] for key in DATABASE_ENVIRONMENT if key in values})
    environment["ATLAS_INSTALL_METHOD"] = "systemd"
    try:
        result = compose_output(
            [str(DESTINATION / "venv/bin/python"), "-c", DATABASE_VERSION_PROBE],
            environment, input="{}", cwd=DESTINATION / "apps/api",
        )
        major = int(result)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("Upgrade blocked before cutover: could not verify the configured Atlas PostgreSQL database. "
                         "Check the protected configuration and database connectivity.") from None
    if major < 17:
        raise ValueError(f"Upgrade blocked before cutover: Atlas requires PostgreSQL 17 or later "
                         f"(configured target {major}). Follow the deployment upgrade guide to migrate before retrying.")
    for executable in ("pg_dump", "pg_restore"):
        try:
            version = compose_output([executable, "--version"], environment)
            client_major = int(version.split()[2].split(".")[0])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            raise ValueError(f"Upgrade blocked before cutover: could not verify {executable}.") from None
        if client_major != major:
            raise ValueError(f"Upgrade blocked before cutover: {executable} must match the configured PostgreSQL major {major}.")
    return prepared


def native_upgrade(values, *, prepared=None):
    from native import DESTINATION, build_application, configure_runtime, configure_worker, ensure_nginx, install_units, start_runtime, stop_runtime, wait_for_health
    import native_ingress
    ingress, needs_nginx = prepared if prepared is not None else native_upgrade_preflight(values)
    ensure_nginx(needs_nginx)  # Package failure precedes the maintenance window.
    account = pwd.getpwnam("atlas")
    os.umask(0o022)
    configure_runtime()
    stop_runtime()  # Legacy installations do not yet have this unit.
    run(["systemctl", "stop", "atlas-web", "atlas-worker", "atlas-api"])
    # Only managed application/configuration-free trees are replaced. Database,
    # /etc/atlas, /var/lib/atlas and the existing venv identity stay in place.
    for name in ("apps", "infra", "vendor"):
        destination = DESTINATION / name
        if destination.is_symlink():
            raise ValueError("Managed installation tree must not be a symlink")
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(ROOT / name, destination)
    build_application(account)
    configure_worker(values)
    install_units()
    start_runtime(values)
    run(["systemctl", "start", "atlas-api", "atlas-web", "atlas-worker"])
    native_ingress.install(ingress)
    wait_for_health(ingress)
    run(["systemctl", "is-active", "--quiet", "atlas-api", "atlas-web", "atlas-worker"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", choices=["docker_compose", "systemd"], required=True)
    parser.add_argument("--env-file", type=Path, help="Existing protected Docker configuration; never overwritten")
    parser.add_argument("--compose-override", action="append", default=[], type=Path,
                        help="Additional Compose file used by the existing deployment (repeatable)")
    parser.add_argument("--validate-only", action="store_true", help="Validate package/prerequisites without changes")
    parser.add_argument("--backup-confirmed", action="store_true", help="Confirm an encrypted Atlas backup has been created/downloaded")
    args = parser.parse_args()
    try:
        metadata = package_identity(args.method)
        if args.method == "systemd" and args.compose_override:
            raise ValueError("Compose overrides are only supported for Docker Compose upgrades")
        if args.method == "systemd" and args.env_file:
            raise ValueError("Native upgrades use the existing /etc/atlas/atlas.env")
        configuration = args.env_file or (ROOT / ".env" if args.method == "docker_compose" else Path("/etc/atlas/atlas.env"))
        # Do not resolve a symlink before the O_NOFOLLOW check.
        configuration = Path(os.path.abspath(configuration))
        values = protected_configuration(configuration, args.method)
        prepared = native_upgrade_preflight(values) if args.method == "systemd" else None
        if args.validate_only:
            if args.method == "docker_compose":
                docker_upgrade(configuration, validate_only=True, overrides=args.compose_override)
            print(f"Package {metadata['version']} ({args.method}) and protected configuration validated; no changes made.")
            return
        if not args.backup_confirmed:
            raise ValueError("Create/download an encrypted Atlas backup first, then pass --backup-confirmed")
        if args.method == "docker_compose":
            docker_upgrade(configuration, overrides=args.compose_override)
        else:
            add_runtime_configuration(configuration, args.method)
            values = protected_configuration(configuration, args.method)
            native_upgrade(values, prepared=prepared)
        print(f"Atlas {metadata['version']} upgrade completed. Confirm login, MFA, health and System Settings build identity.")
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, KeyError, subprocess.SubprocessError):
        raise SystemExit("Upgrade could not complete. Check the verified package, protected configuration and service logs. "
                         "No secrets were regenerated. If services stopped, keep the maintenance window closed and use documented backup recovery.") from None


if __name__ == "__main__":
    main()
