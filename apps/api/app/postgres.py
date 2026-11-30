"""PostgreSQL compatibility at the application and database tooling boundaries."""

MINIMUM_POSTGRES_MAJOR = 17


class UnsupportedPostgres(RuntimeError):
    """The connected database cannot provide Atlas's transaction guarantees."""


def require_supported_postgres(connection) -> int:
    if connection.dialect.name != "postgresql":
        raise UnsupportedPostgres("Atlas requires PostgreSQL 17 or later.")
    # Read the actual Psycopg connection's server version without issuing SQL or
    # starting a transaction. A pooled connection may outlive a server change.
    major = connection.connection.driver_connection.info.server_version // 10000
    if major < MINIMUM_POSTGRES_MAJOR:
        raise UnsupportedPostgres(
            f"Atlas requires PostgreSQL 17 or later (connected to PostgreSQL {major}). "
            "Follow the deployment upgrade guide to migrate the database before retrying."
        )
    return major
