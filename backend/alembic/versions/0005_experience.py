"""Customer and operator experience: live events, notes, unread state, notifications,
copilot drafts and client-supplied message ids.

Live events are an outbox written by database triggers, so every code path (API, action
engine, worker) emits them and nothing is visible before its transaction commits. Rows hold
identifiers only: clients refetch through the normal authorized routes.

Sequence numbers are assigned by a DEFERRED trigger, at commit, while holding the counter
row lock. A plain identity column is assigned at insert time, so a slow transaction could
commit a LOWER number after a reader had moved past it, and that event would be lost.
"""

from alembic import op

revision = "0005"
down_revision = "0004"

TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
STAFF = "current_setting('app.audience', true) = 'staff'"

CONVERSATION_FK = (
    "FOREIGN KEY (tenant_id, conversation_id) "
    "REFERENCES conversations(tenant_id, id) ON DELETE CASCADE"
)
TENANT_COLUMN = "tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE"

TABLES = [
    "ALTER TABLE messages ADD COLUMN client_id uuid",
    # A retried send finds the stored message instead of creating a second one.
    """CREATE UNIQUE INDEX messages_one_per_client_id
  ON messages (tenant_id, conversation_id, role, client_id) WHERE client_id IS NOT NULL""",
    f"""CREATE TABLE conversation_events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  {TENANT_COLUMN},
  conversation_id uuid NOT NULL,
  type text NOT NULL,
  audience text NOT NULL CHECK (audience IN ('customer','staff')),
  ref uuid,
  tenant_seq bigint,
  customer_seq bigint,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  {CONVERSATION_FK})""",
    "CREATE INDEX ON conversation_events (tenant_id, tenant_seq)",
    "CREATE INDEX ON conversation_events (tenant_id, conversation_id, customer_seq)",
    f"""CREATE TABLE event_counters (
  {TENANT_COLUMN},
  scope uuid NOT NULL,
  last bigint NOT NULL,
  PRIMARY KEY (tenant_id, scope))""",
    f"""CREATE TABLE conversation_notes (
  id uuid PRIMARY KEY,
  {TENANT_COLUMN},
  conversation_id uuid NOT NULL,
  author_user_id uuid NOT NULL REFERENCES users(id),
  content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 4000),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  {CONVERSATION_FK})""",
    "CREATE INDEX ON conversation_notes (tenant_id, conversation_id, created_at)",
    f"""CREATE TABLE conversation_reads (
  {TENANT_COLUMN},
  conversation_id uuid NOT NULL,
  user_id uuid NOT NULL REFERENCES users(id),
  last_read_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, conversation_id, user_id),
  {CONVERSATION_FK})""",
    f"""CREATE TABLE notifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  {TENANT_COLUMN},
  conversation_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('escalation','assigned','approval','action_problem')),
  action_id uuid,
  recipient_user_id uuid REFERENCES users(id),
  managers_only boolean NOT NULL DEFAULT false,
  dedupe_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, dedupe_key),
  {CONVERSATION_FK})""",
    "CREATE INDEX ON notifications (tenant_id, created_at DESC)",
    f"""CREATE TABLE notification_reads (
  {TENANT_COLUMN},
  notification_id uuid NOT NULL,
  user_id uuid NOT NULL REFERENCES users(id),
  read_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, notification_id, user_id),
  FOREIGN KEY (tenant_id, notification_id)
    REFERENCES notifications(tenant_id, id) ON DELETE CASCADE)""",
    f"""CREATE TABLE copilot_drafts (
  id uuid PRIMARY KEY,
  {TENANT_COLUMN},
  conversation_id uuid NOT NULL,
  created_by uuid NOT NULL REFERENCES users(id),
  conversation_version integer NOT NULL,
  result jsonb,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  {CONVERSATION_FK})""",
    "CREATE INDEX ON copilot_drafts (tenant_id, created_at)",
]


def _emit(conversation: str, kind: str, audience: str, ref: str) -> str:
    return (
        "INSERT INTO public.conversation_events (tenant_id, conversation_id, type, audience, ref) "
        f"VALUES (NEW.tenant_id, {conversation}, {kind}, {audience}, {ref});"
    )


def _function(name: str, body: str) -> str:
    # SECURITY DEFINER: the app role has no INSERT on events, so it cannot forge them.
    return (
        f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER "
        f"SET search_path = public, pg_temp AS $$\nBEGIN\n{body}\nRETURN NULL;\nEND $$"
    )


FUNCTIONS = {
    "sequence_event": """
  IF NOT EXISTS (SELECT 1 FROM public.conversation_events WHERE id = NEW.id) THEN
    RETURN NULL;
  END IF;
  DECLARE t bigint; c bigint;
  BEGIN
    INSERT INTO public.event_counters AS k VALUES (NEW.tenant_id, NEW.tenant_id, 1)
      ON CONFLICT (tenant_id, scope) DO UPDATE SET last = k.last + 1 RETURNING last INTO t;
    IF NEW.audience = 'customer' THEN
      INSERT INTO public.event_counters AS k VALUES (NEW.tenant_id, NEW.conversation_id, 1)
        ON CONFLICT (tenant_id, scope) DO UPDATE SET last = k.last + 1 RETURNING last INTO c;
    END IF;
    UPDATE public.conversation_events SET tenant_seq = t, customer_seq = c WHERE id = NEW.id;
  END;""",
    "event_from_message": _emit("NEW.conversation_id", "'message.created'", "'customer'", "NEW.id"),
    "event_from_conversation": f"""
  IF TG_OP = 'INSERT' THEN
    {_emit("NEW.id", "'conversation.created'", "'staff'", "NEW.id")}
  ELSIF (NEW.status, NEW.owner_type) IS DISTINCT FROM (OLD.status, OLD.owner_type) THEN
    {_emit("NEW.id", "'conversation.updated'", "'customer'", "NEW.id")}
  ELSIF (NEW.owner_user_id, NEW.priority) IS DISTINCT FROM (OLD.owner_user_id, OLD.priority) THEN
    {_emit("NEW.id", "'conversation.updated'", "'staff'", "NEW.id")}
  END IF;""",
    "event_from_action": f"""
  IF NEW.state IS DISTINCT FROM OLD.state THEN
    {_emit("NEW.conversation_id", "'action.updated'", "'customer'", "NEW.id")}
    IF NEW.state IN ('awaiting_approval','failed','unknown_outcome') THEN
      INSERT INTO public.notifications
        (tenant_id, conversation_id, kind, action_id, managers_only, dedupe_key)
      VALUES (NEW.tenant_id, NEW.conversation_id,
        CASE WHEN NEW.state = 'awaiting_approval' THEN 'approval' ELSE 'action_problem' END,
        NEW.id, NEW.state = 'awaiting_approval', 'action:' || NEW.id || ':' || NEW.state)
      ON CONFLICT (tenant_id, dedupe_key) DO NOTHING;
    END IF;
  END IF;""",
    "event_from_run": f"""
  IF TG_OP = 'INSERT' THEN
    {_emit("NEW.conversation_id", "'turn.started'", "'customer'", "NEW.id")}
  ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
    {_emit("NEW.conversation_id", "'turn.finished'", "'customer'", "NEW.id")}
  END IF;""",
    "event_from_handoff": f"""
  {_emit("NEW.conversation_id", "'handoff.created'", "'staff'", "NEW.id")}
  INSERT INTO public.notifications (tenant_id, conversation_id, kind, dedupe_key)
  VALUES (NEW.tenant_id, NEW.conversation_id, 'escalation', 'handoff:' || NEW.id)
  ON CONFLICT (tenant_id, dedupe_key) DO NOTHING;""",
    "event_from_note": _emit("NEW.conversation_id", "'note.created'", "'staff'", "NEW.id"),
    "event_from_notification": _emit(
        "NEW.conversation_id", "'notification.created'", "'staff'", "NEW.id"
    ),
}

TRIGGERS = {
    "event_from_message": ("messages", "AFTER INSERT"),
    "event_from_conversation": ("conversations", "AFTER INSERT OR UPDATE"),
    "event_from_action": ("actions", "AFTER UPDATE"),
    "event_from_run": ("agent_runs", "AFTER INSERT OR UPDATE"),
    "event_from_handoff": ("handoffs", "AFTER INSERT"),
    "event_from_note": ("conversation_notes", "AFTER INSERT"),
    "event_from_notification": ("notifications", "AFTER INSERT"),
}

# table -> privileges of the API role. Events and counters are written by triggers only.
GRANTS = {
    "conversation_events": "SELECT",
    "event_counters": "",
    "conversation_notes": "SELECT, INSERT",
    "conversation_reads": "SELECT, INSERT, UPDATE",
    "notifications": "SELECT, INSERT",
    "notification_reads": "SELECT, INSERT",
    "copilot_drafts": "SELECT, INSERT, UPDATE",
}
# Customer requests run with audience 'public' and can never see these rows.
STAFF_ONLY = [
    "conversation_notes", "conversation_reads", "notifications", "notification_reads",
    "copilot_drafts",
]  # fmt: skip


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)
    for name, body in FUNCTIONS.items():
        op.execute(_function(name, body))
        op.execute(f"REVOKE ALL ON FUNCTION {name}() FROM PUBLIC")
    for name, (table, timing) in TRIGGERS.items():
        op.execute(
            f"CREATE TRIGGER {name} {timing} ON {table} FOR EACH ROW EXECUTE FUNCTION {name}()"
        )
    op.execute(
        "CREATE CONSTRAINT TRIGGER sequence_event AFTER INSERT ON conversation_events "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION sequence_event()"
    )
    for table, privileges in GRANTS.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
        if privileges:
            op.execute(f"GRANT {privileges} ON {table} TO escalyn_app")
    for table in STAFF_ONLY:
        op.execute(
            f"CREATE POLICY staff_only ON {table} AS RESTRICTIVE "
            f"USING ({STAFF}) WITH CHECK ({STAFF})"
        )
    op.execute(
        "CREATE POLICY staff_events ON conversation_events AS RESTRICTIVE "
        f"USING (audience = 'customer' OR {STAFF})"
    )


def downgrade() -> None:
    for name, (table, _) in TRIGGERS.items():
        op.execute(f"DROP TRIGGER {name} ON {table}")
    for table in [
        "copilot_drafts", "notification_reads", "notifications", "conversation_reads",
        "conversation_notes", "conversation_events", "event_counters",
    ]:  # fmt: skip
        op.execute(f"DROP TABLE {table}")
    for name in FUNCTIONS:
        op.execute(f"DROP FUNCTION {name}()")
    op.execute("DROP INDEX messages_one_per_client_id")
    op.execute("ALTER TABLE messages DROP COLUMN client_id")
