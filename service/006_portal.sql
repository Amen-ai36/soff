-- Preserve historical rows for rollback. Only import profiles for matching approved grants.
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS svc_profile(
  portal_id TEXT PRIMARY KEY NOT NULL REFERENCES svc_grant(portal_id),
  biography TEXT NOT NULL, interests_json TEXT NOT NULL, version INTEGER NOT NULL,
  updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS svc_review(
  claim_id TEXT PRIMARY KEY NOT NULL REFERENCES svc_claim(id),
  reviewer TEXT NOT NULL REFERENCES svc_account(id), reviewed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS svc_profile_history(
  portal_id TEXT NOT NULL, version INTEGER NOT NULL, actor TEXT NOT NULL REFERENCES svc_account(id),
  updated_at TEXT NOT NULL, PRIMARY KEY(portal_id,version));
CREATE TABLE IF NOT EXISTS svc_verified_evidence(
  ref TEXT PRIMARY KEY NOT NULL, owner TEXT NOT NULL REFERENCES svc_account(id),
  portal_id TEXT NOT NULL, valid_until TEXT NOT NULL);
INSERT OR IGNORE INTO svc_profile
SELECT p.portal_id,p.biography,p.interests_json,p.version,p.updated_at FROM svc_portal p
JOIN svc_grant g ON g.portal_id=p.portal_id AND g.account_id=p.account_id
JOIN svc_claim c ON c.id=g.claim_id AND c.status='APPROVED' AND c.account_id=g.account_id
    AND c.portal_id=g.portal_id;
COMMIT;
