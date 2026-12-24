"""Personal knowledge base: notes with their passages, and each person's imports, answers and reports.

When someone leaves the organization, their shared notes stay without an author. Their private notes can no longer be
read by anyone and are deleted with the next change to the organization's notes."""

from alembic import op

revision = "personal_knowledge_base_01"
down_revision = "0001"

TABLES = tuple(
    f"personal_knowledge_base_{name}"
    for name in ("notes", "passages", "queries", "imports", "answers", "reports", "dismissed", "verdicts")
)
MEMBER = "FOREIGN KEY (org_id, user_id) REFERENCES memberships ON DELETE CASCADE"
STATUS = "status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed'))"


def upgrade() -> None:
    op.execute(f"""
    CREATE TABLE personal_knowledge_base_notes (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        author_id uuid,
        from_key boolean NOT NULL,
        author text NOT NULL,
        shared boolean NOT NULL,
        path text NOT NULL,
        digest text NOT NULL,
        title text NOT NULL,
        front_matter text NOT NULL,
        body text NOT NULL,
        noted_on date,
        tags text[] NOT NULL,
        aliases text[] NOT NULL,
        links text[] NOT NULL,
        embedding vector(384),
        version int NOT NULL DEFAULT 1,
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, id),
        FOREIGN KEY (org_id, author_id) REFERENCES memberships ON DELETE SET NULL (author_id)
    );
    CREATE UNIQUE INDEX ON personal_knowledge_base_notes (org_id, author_id, path) WHERE author_id IS NOT NULL;
    CREATE UNIQUE INDEX ON personal_knowledge_base_notes (org_id, path) WHERE from_key;
    CREATE INDEX ON personal_knowledge_base_notes (org_id) WHERE embedding IS NULL;
    CREATE TABLE personal_knowledge_base_passages (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        note_id uuid NOT NULL,
        heading text NOT NULL,
        content text NOT NULL,
        line int NOT NULL,
        terms text[] NOT NULL,
        weights int[] NOT NULL,
        length int NOT NULL,
        embedding vector(384),
        FOREIGN KEY (org_id, note_id) REFERENCES personal_knowledge_base_notes (org_id, id) ON DELETE CASCADE
    );
    CREATE INDEX ON personal_knowledge_base_passages (org_id, note_id);
    CREATE INDEX ON personal_knowledge_base_passages (org_id, id) WHERE embedding IS NULL;
    CREATE TABLE personal_knowledge_base_queries (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        text text NOT NULL,
        embedding vector(384),
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (org_id, text)
    );
    CREATE INDEX ON personal_knowledge_base_queries (org_id, created_at DESC);
    CREATE TABLE personal_knowledge_base_imports (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        user_id uuid,
        {STATUS},
        files jsonb,
        shared boolean NOT NULL,
        remove_missing boolean NOT NULL,
        result jsonb NOT NULL,
        error text,
        created_at timestamptz NOT NULL DEFAULT now(),
        {MEMBER}
    );
    CREATE UNIQUE INDEX ON personal_knowledge_base_imports (org_id, user_id) NULLS NOT DISTINCT
        WHERE status = 'working';
    CREATE INDEX ON personal_knowledge_base_imports (org_id, user_id, id DESC);
    CREATE TABLE personal_knowledge_base_answers (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        user_id uuid,
        question text NOT NULL,
        {STATUS},
        result jsonb NOT NULL DEFAULT '{{}}',
        error text,
        created_at timestamptz NOT NULL DEFAULT now(),
        {MEMBER}
    );
    CREATE INDEX ON personal_knowledge_base_answers (org_id, user_id, id DESC);
    CREATE TABLE personal_knowledge_base_reports (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        user_id uuid,
        run int NOT NULL DEFAULT 1,
        {STATUS},
        result jsonb NOT NULL DEFAULT '{{}}',
        error text,
        started_at timestamptz NOT NULL DEFAULT now(),
        looked_at timestamptz,
        UNIQUE NULLS NOT DISTINCT (org_id, user_id),
        {MEMBER}
    );
    CREATE TABLE personal_knowledge_base_dismissed (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        user_id uuid,
        key text NOT NULL,
        UNIQUE NULLS NOT DISTINCT (org_id, user_id, key),
        {MEMBER}
    );
    CREATE TABLE personal_knowledge_base_verdicts (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        user_id uuid,
        key text NOT NULL,
        run int NOT NULL DEFAULT 1,
        {STATUS},
        pair jsonb NOT NULL,
        result jsonb NOT NULL DEFAULT '{{}}',
        error text,
        UNIQUE NULLS NOT DISTINCT (org_id, user_id, key),
        {MEMBER}
    );
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
