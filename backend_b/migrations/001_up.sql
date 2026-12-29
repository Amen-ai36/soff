CREATE TABLE account (
    id text PRIMARY KEY, username text UNIQUE NOT NULL, password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('user','admin'))
);
CREATE TABLE session (
    secret_hash text PRIMARY KEY, account_id text REFERENCES account(id),
    csrf_token text NOT NULL, created_at timestamptz NOT NULL, seen_at timestamptz NOT NULL
);
CREATE TABLE rate_bucket (
    subject text NOT NULL, category text NOT NULL, minute bigint NOT NULL,
    hits integer NOT NULL, PRIMARY KEY (subject, category, minute)
);
CREATE TABLE idempotency (
    actor text NOT NULL, operation text NOT NULL, request_key text NOT NULL,
    fingerprint text NOT NULL, response jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (actor,operation,request_key)
);
CREATE TABLE release (
    id text PRIMARY KEY, upstream_token text, published_at timestamptz NOT NULL,
    real_count integer NOT NULL, simulated_count integer NOT NULL, active boolean NOT NULL
);
CREATE UNIQUE INDEX one_active_release ON release (active) WHERE active;
CREATE TABLE work (
    release_id text NOT NULL REFERENCES release(id) ON DELETE CASCADE,
    id text NOT NULL, payload jsonb NOT NULL, PRIMARY KEY (release_id,id)
);
CREATE TABLE scholar (
    release_id text NOT NULL REFERENCES release(id) ON DELETE CASCADE,
    id text NOT NULL, payload jsonb NOT NULL, PRIMARY KEY (release_id,id)
);
CREATE TABLE evidence (
    id text PRIMARY KEY, owner text NOT NULL REFERENCES account(id),
    media_type text NOT NULL, payload bytea, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE claim (
    id text PRIMARY KEY, scholar_id text NOT NULL, applicant text NOT NULL REFERENCES account(id),
    statement text NOT NULL, previous_id text REFERENCES claim(id),
    status text NOT NULL CHECK (status IN ('PENDING','APPROVED','REJECTED')),
    version integer NOT NULL DEFAULT 1, submitted_at timestamptz NOT NULL DEFAULT now(),
    reviewer text REFERENCES account(id), decided_at timestamptz, reason text,
    CHECK (reviewer IS NULL OR reviewer <> applicant)
);
CREATE UNIQUE INDEX one_pending_claim ON claim (applicant,scholar_id) WHERE status='PENDING';
CREATE INDEX claim_by_status ON claim(status,submitted_at,id);
CREATE TABLE claim_evidence (
    application_id text NOT NULL REFERENCES claim(id), evidence_id text NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (application_id,evidence_id)
);
CREATE INDEX evidence_uses ON claim_evidence(evidence_id);
CREATE TABLE portal (
    scholar_id text PRIMARY KEY, owner text NOT NULL REFERENCES account(id),
    approved_claim text UNIQUE NOT NULL REFERENCES claim(id), version integer NOT NULL DEFAULT 1,
    biography text, homepage text, interests jsonb NOT NULL DEFAULT '[]',
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX portal_by_owner ON portal(owner);
CREATE TABLE display_selection (
    scholar_id text NOT NULL REFERENCES portal(scholar_id), work_id text NOT NULL,
    visible boolean NOT NULL, PRIMARY KEY(scholar_id,work_id)
);
CREATE TABLE governance (
    id text PRIMARY KEY, author text NOT NULL REFERENCES account(id), work_id text NOT NULL,
    work_version integer NOT NULL, proposed_changes jsonb NOT NULL, reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor text NOT NULL REFERENCES account(id),
    operation text NOT NULL, resource_id text NOT NULL, detail jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
