from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
import pytest

from app.postgres import UnsupportedPostgres, require_supported_postgres
from scripts import start


def connection(version, dialect="postgresql"):
    info = SimpleNamespace(server_version=version)
    return SimpleNamespace(
        dialect=SimpleNamespace(name=dialect),
        connection=SimpleNamespace(driver_connection=SimpleNamespace(info=info)),
    )


@pytest.mark.parametrize(("version", "major"), [(170000, 17), (170012, 17), (180001, 18)])
def test_supported_server_uses_driver_version_without_starting_a_transaction(version, major):
    assert require_supported_postgres(connection(version)) == major


@pytest.mark.parametrize(("version", "dialect"), [(160016, "postgresql"), (0, "sqlite")])
def test_unsupported_server_is_refused(version, dialect):
    with pytest.raises(UnsupportedPostgres, match="requires PostgreSQL 17 or later"):
        require_supported_postgres(connection(version, dialect))


def test_offline_alembic_refuses_before_emitting_sql(monkeypatch):
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    output = StringIO()
    with pytest.raises(SystemExit, match="live PostgreSQL 17.*rerun Alembic without --sql"):
        command.upgrade(Config("alembic.ini", output_buffer=output), "20261122_0034:20261125_0035", sql=True)
    assert output.getvalue() == ""


def test_startup_refuses_unsupported_server_before_state_changes(monkeypatch):
    monkeypatch.setattr(start, "_secret_key", lambda: None)
    monkeypatch.setattr(start, "data_encryption_key", lambda **kwargs: None)
    monkeypatch.setattr(start, "build_metadata", lambda: None)

    def connect():
        require_supported_postgres(connection(160016))

    def would_mutate(*args, **kwargs):
        pytest.fail("Startup must refuse the server before retry, cleanup or migration")

    monkeypatch.setattr(start, "engine", SimpleNamespace(connect=connect))
    monkeypatch.setattr(start.time, "sleep", would_mutate)
    monkeypatch.setattr(start.subprocess, "run", would_mutate)
    from app.services import backup_runtime
    monkeypatch.setattr(backup_runtime, "cleanup_stale", would_mutate)
    with pytest.raises(SystemExit, match="connected to PostgreSQL 16"):
        start.main()
