BEGIN;

CREATE TABLE users (
  id text PRIMARY KEY CHECK (id ~ '^usr_[0-9a-f]{32}$'),
  username text NOT NULL UNIQUE CHECK (
    username = lower(username) AND username ~ '^[a-z][a-z0-9_-]{1,31}$'
  ),
  role text NOT NULL CHECK (role IN ('operator','engineer','admin','auditor')),
  password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Authentication audit rows deliberately contain only keyed hashes of the
-- attempted username and client fingerprint. Raw credentials and identifiers
-- supplied to a failed login are never persisted here.
CREATE TABLE auth_events (
  id text PRIMARY KEY CHECK (id ~ '^aut_[0-9a-f]{32}$'),
  event_type text NOT NULL CHECK (event_type IN (
    'login_succeeded','login_failed','login_throttled',
    'ws_ticket_issued','ws_ticket_consumed'
  )),
  actor_user_id text REFERENCES users(id),
  username_hash text CHECK (username_hash IS NULL OR username_hash ~ '^[0-9a-f]{64}$'),
  fingerprint_hash text CHECK (fingerprint_hash IS NULL OR fingerprint_hash ~ '^[0-9a-f]{64}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (
    (event_type='login_succeeded' AND actor_user_id IS NOT NULL AND
      username_hash IS NOT NULL AND fingerprint_hash IS NOT NULL) OR
    (event_type IN ('login_failed','login_throttled') AND actor_user_id IS NULL AND
      username_hash IS NOT NULL AND fingerprint_hash IS NOT NULL) OR
    (event_type IN ('ws_ticket_issued','ws_ticket_consumed') AND
      actor_user_id IS NOT NULL AND username_hash IS NULL)
  )
);
CREATE INDEX auth_events_throttle_idx
  ON auth_events(event_type,username_hash,fingerprint_hash,created_at DESC);
CREATE INDEX auth_events_actor_idx
  ON auth_events(actor_user_id,created_at DESC);

CREATE TABLE ws_auth_tickets (
  id text PRIMARY KEY CHECK (id ~ '^wst_[0-9a-f]{32}$'),
  ticket_hash text NOT NULL UNIQUE CHECK (ticket_hash ~ '^[0-9a-f]{64}$'),
  user_id text NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz,
  CHECK (expires_at > created_at AND expires_at <= created_at + interval '60 seconds'),
  CHECK (consumed_at IS NULL OR consumed_at >= created_at)
);
CREATE INDEX ws_auth_tickets_expiry_idx
  ON ws_auth_tickets(expires_at) WHERE consumed_at IS NULL;

CREATE FUNCTION enforce_ws_auth_ticket_one_use() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.id <> OLD.id OR NEW.ticket_hash <> OLD.ticket_hash OR
     NEW.user_id <> OLD.user_id OR NEW.created_at <> OLD.created_at OR
     NEW.expires_at <> OLD.expires_at OR OLD.consumed_at IS NOT NULL OR
     NEW.consumed_at IS NULL THEN
    RAISE EXCEPTION 'ws ticket rows are immutable except for first consumption';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER ws_auth_tickets_one_use
BEFORE UPDATE ON ws_auth_tickets
FOR EACH ROW EXECUTE FUNCTION enforce_ws_auth_ticket_one_use();

GRANT SELECT, INSERT, UPDATE ON users TO yb_app,yb_truth;
GRANT SELECT, INSERT, UPDATE(consumed_at) ON ws_auth_tickets TO yb_app,yb_truth;
GRANT SELECT, INSERT ON auth_events TO yb_app,yb_truth;
REVOKE DELETE ON users,ws_auth_tickets FROM yb_app,yb_truth;
REVOKE UPDATE, DELETE ON auth_events FROM yb_app,yb_truth;

COMMIT;
