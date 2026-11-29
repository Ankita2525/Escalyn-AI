"""Business actions: verification, action state machine, policy decisions, checkpoint cleanup.

The database enforces the safety-critical rules itself, so an application bug cannot:
  * skip a state (trigger on allowed transitions; new rows must start as 'proposed'),
  * change what was confirmed or approved (identity and parameter columns are immutable),
  * execute without the required confirmation/approval of exactly those parameters (CHECKs),
  * hold two open actions of one type on one resource (partial unique index).
"""

from alembic import op

revision = "0004"
down_revision = "0003"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
STATES = (
    "'proposed','awaiting_confirmation','awaiting_approval','authorized','executing',"
    "'succeeded','failed','rejected','unknown_outcome'"
)
OPEN = (
    "'proposed','awaiting_confirmation','awaiting_approval','authorized','executing',"
    "'unknown_outcome'"
)
RUNNABLE = "'authorized','executing','succeeded','unknown_outcome'"

TABLES = [
    "ALTER TABLE conversations ADD COLUMN ownership_epoch integer NOT NULL DEFAULT 0",
    "ALTER TABLE customer_sessions ADD COLUMN verified_until timestamptz",
    "ALTER TABLE agent_runs ADD COLUMN session_id uuid",
    "ALTER TABLE messages ADD COLUMN sensitive boolean NOT NULL DEFAULT false",
    "ALTER TABLE messages ADD COLUMN action_id uuid",
    "ALTER TABLE messages ADD COLUMN action_event text",
    """CREATE TABLE verification_challenges (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  session_id uuid NOT NULL,
  email_hash text NOT NULL,
  customer_ref text,
  customer_name text,
  customer_email text,
  code_hash text NOT NULL,
  expires_at timestamptz NOT NULL,
  attempts integer NOT NULL DEFAULT 0,
  consumed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES customer_sessions(tenant_id, id) ON DELETE CASCADE)""",
    "CREATE INDEX ON verification_challenges (tenant_id, session_id, created_at)",
    "CREATE INDEX ON verification_challenges (tenant_id, email_hash, created_at)",
    f"""CREATE TABLE actions (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  session_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  run_id uuid NOT NULL,
  turn_id uuid NOT NULL,
  type text NOT NULL CHECK (type IN ('request_refund','cancel_order','create_support_ticket')),
  resource_id text NOT NULL,
  params jsonb NOT NULL,
  params_hash text NOT NULL,
  idempotency_key text NOT NULL,
  state text NOT NULL DEFAULT 'proposed' CHECK (state IN ({STATES})),
  requires_confirmation boolean NOT NULL,
  requires_approval boolean NOT NULL,
  ownership_epoch integer NOT NULL,
  confirmed_at timestamptz,
  confirmed_params_hash text,
  approved_by uuid REFERENCES users(id),
  approved_at timestamptz,
  approved_params_hash text,
  retry_authorized_by uuid REFERENCES users(id),
  retry_epoch integer,
  send_count integer NOT NULL DEFAULT 0,
  exec_token text,
  exec_lease_expires_at timestamptz,
  result jsonb,
  error_code text,
  expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, idempotency_key),
  -- A turn that reruns after a crash finds its own proposal instead of making another.
  UNIQUE (tenant_id, turn_id, type, resource_id),
  CONSTRAINT confirmation_required CHECK (
    state NOT IN ({RUNNABLE}) OR NOT requires_confirmation
    OR (confirmed_at IS NOT NULL AND confirmed_params_hash IS NOT DISTINCT FROM params_hash)),
  CONSTRAINT approval_required CHECK (
    state NOT IN ({RUNNABLE}) OR NOT requires_approval
    OR (approved_by IS NOT NULL AND approved_at IS NOT NULL
        AND approved_params_hash IS NOT DISTINCT FROM params_hash)),
  FOREIGN KEY (tenant_id, conversation_id)
    REFERENCES conversations(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, session_id) REFERENCES customer_sessions(tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customers(tenant_id, id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE)""",
    f"""CREATE UNIQUE INDEX actions_one_open_per_resource
  ON actions (tenant_id, type, resource_id) WHERE state IN ({OPEN})""",
    "CREATE INDEX ON actions (tenant_id, conversation_id, created_at)",
    "CREATE INDEX ON actions (tenant_id, state, created_at)",
    "CREATE INDEX ON actions (tenant_id, customer_id, type, created_at)",
    """CREATE TABLE action_transitions (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  action_id uuid NOT NULL,
  from_state text,
  to_state text NOT NULL,
  actor_type text NOT NULL CHECK (actor_type IN ('user','customer','system','agent')),
  actor_id text NOT NULL,
  reason text,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (tenant_id, action_id) REFERENCES actions(tenant_id, id) ON DELETE CASCADE)""",
    "CREATE INDEX ON action_transitions (tenant_id, action_id, id)",
    """CREATE TABLE policy_decisions (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL,
  run_id uuid,
  action_id uuid,
  stage text NOT NULL CHECK (stage IN ('propose','confirm','approve','execute','verify')),
  operation text NOT NULL,
  check_name text NOT NULL,
  passed boolean NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (tenant_id, conversation_id)
    REFERENCES conversations(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, action_id) REFERENCES actions(tenant_id, id) ON DELETE CASCADE)""",
    "CREATE INDEX ON policy_decisions (tenant_id, action_id, id)",
    "CREATE INDEX ON policy_decisions (tenant_id, run_id, id)",
    """ALTER TABLE messages ADD FOREIGN KEY (tenant_id, action_id)
  REFERENCES actions(tenant_id, id) ON DELETE CASCADE""",
    # One customer-visible notice per action event, however often the workflow is resumed.
    """CREATE UNIQUE INDEX messages_one_per_action_event
  ON messages (tenant_id, action_id, action_event) WHERE action_id IS NOT NULL""",
    # A handoff can now come from an action outcome as well as from a turn.
    "ALTER TABLE handoffs ALTER COLUMN run_id DROP NOT NULL",
    "ALTER TABLE handoffs ADD COLUMN action_id uuid",
    """ALTER TABLE handoffs ADD FOREIGN KEY (tenant_id, action_id)
  REFERENCES actions(tenant_id, id) ON DELETE CASCADE""",
    """CREATE UNIQUE INDEX handoffs_one_per_action ON handoffs (tenant_id, action_id)
  WHERE action_id IS NOT NULL""",
]

GUARDS = [
    """CREATE FUNCTION guard_action_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'proposed' OR NEW.confirmed_at IS NOT NULL OR NEW.approved_by IS NOT NULL THEN
      RAISE EXCEPTION 'actions must be created as proposed and unauthorized'
        USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;
  IF (NEW.id, NEW.tenant_id, NEW.conversation_id, NEW.session_id, NEW.customer_id, NEW.run_id,
      NEW.turn_id, NEW.type, NEW.resource_id, NEW.params, NEW.params_hash, NEW.idempotency_key,
      NEW.requires_confirmation, NEW.requires_approval, NEW.ownership_epoch)
     IS DISTINCT FROM
     (OLD.id, OLD.tenant_id, OLD.conversation_id, OLD.session_id, OLD.customer_id, OLD.run_id,
      OLD.turn_id, OLD.type, OLD.resource_id, OLD.params, OLD.params_hash, OLD.idempotency_key,
      OLD.requires_confirmation, OLD.requires_approval, OLD.ownership_epoch) THEN
    RAISE EXCEPTION 'action identity and parameters are immutable'
      USING ERRCODE = 'check_violation';
  END IF;
  -- Who confirmed and approved, once recorded, cannot be rewritten.
  IF (OLD.confirmed_at IS NOT NULL AND (NEW.confirmed_at, NEW.confirmed_params_hash)
        IS DISTINCT FROM (OLD.confirmed_at, OLD.confirmed_params_hash))
     OR (OLD.approved_by IS NOT NULL
        AND (NEW.approved_by, NEW.approved_at, NEW.approved_params_hash)
        IS DISTINCT FROM (OLD.approved_by, OLD.approved_at, OLD.approved_params_hash)) THEN
    RAISE EXCEPTION 'recorded authorization is immutable' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.state IN ('succeeded','failed','rejected') THEN
    RAISE EXCEPTION 'action is in a final state' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.state <> OLD.state AND NOT (OLD.state, NEW.state) IN (
      ('proposed','awaiting_confirmation'), ('proposed','awaiting_approval'),
      ('proposed','authorized'), ('proposed','rejected'),
      ('awaiting_confirmation','awaiting_approval'), ('awaiting_confirmation','authorized'),
      ('awaiting_confirmation','rejected'),
      ('awaiting_approval','authorized'), ('awaiting_approval','rejected'),
      ('authorized','executing'), ('authorized','rejected'), ('authorized','failed'),
      ('executing','succeeded'), ('executing','failed'), ('executing','unknown_outcome'),
      ('unknown_outcome','succeeded'), ('unknown_outcome','failed'),
      ('unknown_outcome','authorized')) THEN
    RAISE EXCEPTION 'illegal action transition % -> %', OLD.state, NEW.state
      USING ERRCODE = 'check_violation';
  END IF;
  -- Re-sending an uncertain operation is only possible with a named staff member.
  IF OLD.state = 'unknown_outcome' AND NEW.state = 'authorized'
     AND (NEW.retry_authorized_by IS NULL OR NEW.retry_epoch IS NULL) THEN
    RAISE EXCEPTION 'retry needs staff authorization' USING ERRCODE = 'check_violation';
  END IF;
  NEW.updated_at := clock_timestamp();
  RETURN NEW;
END $$""",
    """CREATE TRIGGER actions_guard BEFORE INSERT OR UPDATE ON actions
  FOR EACH ROW EXECUTE FUNCTION guard_action_change()""",
    # ---- checkpoint lifecycle ----------------------------------------------------------
    # LangGraph's tables have no foreign keys, so deleting a conversation (directly, or by
    # deleting its tenant) removes them here, in the SAME transaction. SECURITY DEFINER lets
    # the cleanup run whoever deletes. `lg` may not exist yet (it is created after alembic).
    """CREATE FUNCTION delete_checkpoints(prefix text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE removed bigint := 0;
BEGIN
  IF to_regclass('lg.checkpoints') IS NULL THEN RETURN 0; END IF;
  EXECUTE 'DELETE FROM lg.checkpoint_writes WHERE starts_with(thread_id, $1)' USING prefix;
  EXECUTE 'DELETE FROM lg.checkpoint_blobs WHERE starts_with(thread_id, $1)' USING prefix;
  EXECUTE 'DELETE FROM lg.checkpoints WHERE starts_with(thread_id, $1)' USING prefix;
  GET DIAGNOSTICS removed = ROW_COUNT;
  RETURN removed;
END $$""",
    "REVOKE ALL ON FUNCTION delete_checkpoints(text) FROM PUBLIC",
    """CREATE FUNCTION forget_conversation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM public.delete_checkpoints(OLD.tenant_id::text || ':' || OLD.id::text || ':');
  RETURN OLD;
END $$""",
    """CREATE TRIGGER conversations_forget AFTER DELETE ON conversations
  FOR EACH ROW EXECUTE FUNCTION forget_conversation()""",
    """CREATE FUNCTION forget_tenant() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM public.delete_checkpoints(OLD.id::text || ':');
  RETURN OLD;
END $$""",
    """CREATE TRIGGER tenants_forget AFTER DELETE ON tenants
  FOR EACH ROW EXECUTE FUNCTION forget_tenant()""",
    # Bounded retention. Cross-tenant by design, so it can only DELETE what is already
    # finished or orphaned, and returns nothing but counts. Thread ids are
    # "<tenant>:<conversation>:<turn id | action-<action id>>".
    """CREATE FUNCTION purge_checkpoints(finished interval, stale interval, batch integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE victim text; purged integer := 0;
BEGIN
  IF finished < interval '0' OR stale < finished OR batch < 1 THEN
    RAISE EXCEPTION 'invalid retention window';
  END IF;
  UPDATE agent_runs SET status = 'abandoned', lease_owner = NULL, finished_at = now()
   WHERE status IN ('interrupted','running') AND created_at < now() - stale
     AND (lease_expires_at IS NULL OR lease_expires_at < now());
  DELETE FROM verification_challenges WHERE expires_at < now() - interval '1 day';
  -- Expiry is also checked whenever someone acts on a request. This closes the ones nobody
  -- ever touches, so their checkpoints can age out. Only never-sent requests: anything that
  -- may have reached the commerce system stays open until it is reconciled.
  WITH due AS (
    SELECT id, state FROM actions
     WHERE send_count = 0
       AND ((state IN ('awaiting_confirmation','awaiting_approval') AND expires_at < now())
         OR (state = 'authorized' AND updated_at < now() - stale))
     FOR UPDATE SKIP LOCKED),
  closed AS (
    UPDATE actions a SET state = 'rejected', error_code = 'expired' FROM due
     WHERE a.id = due.id
    RETURNING a.tenant_id, a.id, due.state AS was)
  INSERT INTO action_transitions
    (tenant_id, action_id, from_state, to_state, actor_type, actor_id, reason)
  SELECT tenant_id, id, was, 'rejected', 'system', 'retention', 'expired' FROM closed;
  IF to_regclass('lg.checkpoints') IS NULL THEN RETURN 0; END IF;
  FOR victim IN EXECUTE
    'SELECT DISTINCT c.thread_id FROM lg.checkpoints c WHERE
       EXISTS (SELECT 1 FROM public.agent_runs r
         WHERE c.thread_id = r.tenant_id::text || '':'' || r.conversation_id::text || '':''
                             || r.turn_id::text
           AND r.status IN (''completed'',''suppressed'',''abandoned'',''failed'')
           AND COALESCE(r.finished_at, r.created_at) <= now() - $1)
       OR EXISTS (SELECT 1 FROM public.actions a
         WHERE c.thread_id = a.tenant_id::text || '':'' || a.conversation_id::text
                             || ''\\:action-'' || a.id::text
           AND a.state IN (''succeeded'',''failed'',''rejected'')
           AND a.updated_at <= now() - $1)
       OR NOT EXISTS (SELECT 1 FROM public.conversations v
         WHERE v.tenant_id::text = split_part(c.thread_id, '':'', 1)
           AND v.id::text = split_part(c.thread_id, '':'', 2))
     LIMIT $2'
    USING finished, batch
  LOOP
    PERFORM delete_checkpoints(victim);
    purged := purged + 1;
  END LOOP;
  RETURN purged;
END $$""",
    "REVOKE ALL ON FUNCTION purge_checkpoints(interval, interval, integer) FROM PUBLIC",
    "GRANT EXECUTE ON FUNCTION purge_checkpoints(interval, interval, integer) TO escalyn_worker",
]

GRANTS = {
    "verification_challenges": "SELECT, INSERT, UPDATE",
    "actions": "SELECT, INSERT, UPDATE",
    "action_transitions": "SELECT, INSERT",
    "policy_decisions": "SELECT, INSERT",
}


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)
    for statement in GUARDS:
        op.execute(statement)
    for table, privileges in GRANTS.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
        op.execute(f"GRANT {privileges} ON {table} TO escalyn_app")
    # Children (messages, runs, actions, ...) go by ON DELETE CASCADE; RLS still applies.
    op.execute("GRANT DELETE ON conversations TO escalyn_app")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON conversations FROM escalyn_app")
    op.execute("DROP TRIGGER conversations_forget ON conversations")
    op.execute("DROP TRIGGER tenants_forget ON tenants")
    op.execute("DELETE FROM handoffs WHERE run_id IS NULL")
    op.execute("DROP INDEX handoffs_one_per_action")
    op.execute("ALTER TABLE handoffs DROP COLUMN action_id")
    op.execute("ALTER TABLE handoffs ALTER COLUMN run_id SET NOT NULL")
    op.execute("DROP INDEX messages_one_per_action_event")
    for column in ["action_id", "action_event", "sensitive"]:
        op.execute(f"ALTER TABLE messages DROP COLUMN {column}")
    for table in ["policy_decisions", "action_transitions", "actions", "verification_challenges"]:
        op.execute(f"DROP TABLE {table}")
    for function in [
        "guard_action_change()", "forget_conversation()", "forget_tenant()",
        "purge_checkpoints(interval, interval, integer)", "delete_checkpoints(text)",
    ]:  # fmt: skip
        op.execute(f"DROP FUNCTION {function}")
    op.execute("ALTER TABLE agent_runs DROP COLUMN session_id")
    op.execute("ALTER TABLE customer_sessions DROP COLUMN verified_until")
    op.execute("ALTER TABLE conversations DROP COLUMN ownership_epoch")
