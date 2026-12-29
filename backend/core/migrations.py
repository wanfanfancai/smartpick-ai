"""Forward-only, transactional schema upgrades for the pilot database."""

from backend.core.repository import db, query

MIGRATIONS = {
    1: (
        """create table staff_accounts (
            username text primary key, password text not null, role text not null
            check(role in ('clerk','manager','knowledge_admin')), scope int not null,
            active int not null default 1)""",
        """create table staff_sessions (
            token text primary key, username text not null references staff_accounts(username),
            expires bigint not null)""",
        "create index staff_sessions_expiry on staff_sessions(expires)",
        """create table staff_audit (
            id text primary key, created bigint not null, username text not null,
            role text not null, store int not null, action text not null,
            target text not null, request_id text not null)""",
        "create index staff_audit_store on staff_audit(store,created)",
        "create index staff_audit_target on staff_audit(store,target,action,created)",
    ),
    2: (
        """create table preferences (
        merchant int not null, visitor text not null, version text not null,
        updated bigint not null, expires bigint not null, settings text not null,
        enabled int not null check(enabled in (0,1)), primary key(merchant,visitor))""",
    ),
    3: (
        """create table booking_checkpoints (
            chat_id text primary key, s int not null, visitor text not null,
            revision int not null, task text not null, schema_version int not null,
            expires bigint not null, snapshot text not null)""",
        "create index booking_checkpoint_expiry on booking_checkpoints(expires)",
    ),
}


def migrate():
    with db.begin() as conn:
        query(conn, "create table if not exists schema_migrations(version int primary key)")
        for version, statements in MIGRATIONS.items():
            # Claim each version inside the same transaction as its DDL.
            if query(
                conn, "insert into schema_migrations values(:v) on conflict do nothing", v=version
            ).rowcount:
                for statement in statements:
                    query(conn, statement)
