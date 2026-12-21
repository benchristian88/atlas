"""Fresh supported Compose installation, usable from an SSH terminal."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from configuration import ROOT, compose_postgres_storage, generate_configuration


def check_fresh_postgres(compose):
    # The real env-file does not exist yet. These values only resolve required
    # interpolation for the read-only Compose config command.
    env = os.environ | dict.fromkeys(("POSTGRES_PASSWORD", "AUTH_SECRET_KEY", "ATLAS_DATA_ENCRYPTION_KEY"), "preflight")
    preflight = [*compose, "--env-file", os.devnull, "config", "--format", "json"]
    try:
        config = subprocess.run(preflight, env=env, check=True, capture_output=True, text=True, timeout=30).stdout
        volume, _ = compose_postgres_storage(json.loads(config))
        volumes = subprocess.run(["docker", "volume", "ls", "--format", "{{.Name}}"],
                                 check=True, capture_output=True, text=True, timeout=30).stdout.splitlines()
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        raise ValueError("Cannot verify the selected PostgreSQL volume. Check Docker and the Compose project before installing.") from None
    if volume in volumes:
        raise ValueError(f"Fresh installation requires a new PostgreSQL volume. Preserve the existing volume {volume!r} "
                         "and use the original configuration with the upgrade guide, or choose a new Compose project.")


def main():
    parser = argparse.ArgumentParser(description="Install Atlas using Docker Compose")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--manual-only", action="store_true", help="Install the Atlas knowledge plane without starting the local runtime")
    args = parser.parse_args()
    configuration = args.env_file.absolute()
    compose = ["docker", "compose", "-f", str(ROOT / "infra/docker/docker-compose.yml")]
    try:
        if configuration.exists() or configuration.is_symlink():
            raise FileExistsError(configuration)
        check_fresh_postgres(compose)
        ingress = generate_configuration(configuration, "docker_compose", runtime_enabled=not args.manual_only)
    except FileExistsError:
        raise SystemExit("Configuration already exists; refusing to overwrite it. Use the documented start/reset commands to resume.") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    compose += ["--env-file", str(configuration)]
    env = os.environ | {"COMPOSE_REMOVE_ORPHANS": "0"}
    services = ["gateway", "api", "web", "worker", "postgres"]
    subprocess.run(compose + ["up", "-d", "--build", "--wait", "--wait-timeout", "300", *services], env=env, check=True)
    if not args.manual_only:
        try:
            subprocess.run(compose + ["up", "-d", "--build", "--wait", "--wait-timeout", "60", "runtime"], env=env, check=True)
        except (OSError, subprocess.SubprocessError):
            print("Local runtime is unavailable; Atlas knowledge services are ready. Inspect the runtime service and Runtime page.")
    access_url = f"http://{ingress['ATLAS_BIND_ADDRESS']}:{ingress['ATLAS_PORT']}"
    subprocess.run(compose + ["exec", "-T", "api", "python", "-m", "scripts.setup_code", "reset",
                              "--access-url", access_url], check=True)


if __name__ == "__main__":
    main()
