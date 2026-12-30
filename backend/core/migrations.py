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
    4: (
        """create table if not exists kb_docs(id text primary key,tenant int not null,title text not null,version int not null,status text not null,expires text not null,created bigint,remote int,unique(tenant,title,version))""",
        """create table if not exists kb_parts(doc text references kb_docs(id),seq int,page int,body text,embedding text,primary key(doc,seq))""",
        "create unique index if not exists kb_active on kb_docs(tenant,title) where status='published'",
        "alter table kb_docs add column content_hash text",
        "alter table kb_docs add column source text not null default ''",
        "alter table kb_docs add column store_scope int not null default -1",
        "alter table kb_docs add column channel text not null default 'dealer'",
        """create unique index kb_content on kb_docs(tenant,title,store_scope,channel,expires,content_hash)
            where content_hash is not null""",
        "alter table kb_parts add column section text not null default ''",
        "alter table kb_parts add column parent_seq int",
        "alter table kb_parts add column embedding_model text",
        "alter table kb_parts add column embedding_hash text",
        "drop index kb_active",
        """create unique index kb_active on kb_docs(tenant,title,store_scope,channel)
        where status='published'""",
        "update kb_docs set remote=0",
    ),
    5: ("alter table kb_docs add column reviewed int not null default 0",),
    6: (
        '''create table ai_days(day text, merchant int, held bigint not null,
        primary key(day,merchant))''',
        '''create table ai_calls(id text primary key, day text not null, merchant int not null,
        request_id text not null, tool text not null, model text not null, kind text not null, attempt int not null,
        tariff text not null, reserved bigint not null, status text not null,
        input_tokens bigint, cached_tokens bigint, output_tokens bigint, cost bigint)''',
        "create index ai_calls_day on ai_calls(day, merchant)",
    ),
    7: (
        '''create table partner_feed(s int primary key, binding text not null,
        revision bigint not null, observed bigint not null, event_id text not null)''',
        '''create table partner_events(s int not null, event_id text not null,
        fingerprint text not null, request_id text not null, primary key(s,event_id))''',
        '''create table visit_outbox(id text primary key,s int not null,binding text not null,
        visit text not null,seq int not null,payload text not null,request_id text not null,
        state text not null,attempts int not null,due bigint not null,lease text not null,
        error text not null,unique(visit,seq))''',
        "create index outbox_pending on visit_outbox(s,state,due)",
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
