"""Fail closed when the deployed database cannot safely support this build."""

from pathlib import Path

from app.db import db

# Children precede their parents. This is also the deletion contract: adding a
# user-owned table to erasure automatically includes it in the schema check.
ERASURE_TABLES = (
    "pilot_funnel_counters",
    "chat_public_notes",
    "chat_reply_drafts",
    "chat_context_messages",
    "chat_permissions",
    "artifact_versions",
    "artifacts",
    "user_memory_facts",
    "smart_choice_matrices",
    "user_session_contexts",
    "brain_proposals",
    "web_watcher_changes",
    "web_watcher_targets",
    "auth_hub_sessions",
    "auth_hub_accounts",
    "telegram_voice_reply_settings",
    "telegram_business_collection_consent",
    "telegram_business_bindings",
    "learning_reminder_scans",
    "learning_reminders",
    "learning_linked_cards",
    "learning_creation_receipts",
    "learning_reviews",
    "learning_task_topics",
    "learning_cards",
    "learning_topics",
    "learning_subjects",
    "calendar_oauth_sessions",
    "calendar_change_outbox",
    "calendar_notifications",
    "calendar_graph_watch",
    "calendar_graph_state",
    "calendar_imports",
    "calendar_events",
    "calendar_sources",
    "queue_turns",
    "outbound_limits",
    "study_sessions",
    "device_task_progress",
    "task_action_receipts",
    "source_task_evidence",
    "extraction_receipts",
    "extraction_spans",
    "extraction_sessions",
    "artifact_origins",
    "origin_authorizations",
    "origin_tombstones",
    "document_originals",
    "telegram_edits",
    "task_lineage",
    "task_evidence",
    "proposal_details",
    "conversation_turns",
    "document_sizes",
    "attempts",
    "study_pack_attempts",
    "study_pack_regenerations",
    "study_pack_versions",
    "resources",
    "local_vectors",
    "chunks",
    "document_policy",
    "documents",
    "task_details",
    "tasks",
    "message_details",
    "messages",
    "source_secrets",
    "source_options",
    "bot_routes",
    "subscriptions",
    "sources",
    "conversations",
    "proposals",
    "plans",
    "schedule_details",
    "schedules",
    "cloud_grants",
    "runtime_preferences",
    "link_codes",
    "usage_daily",
    "ai_usage",
    "sync_outbox",
    "sync_receipts",
    "sync_entities",
    "sync_settings",
    "sync_inbox",
    "sync_conflicts",
    "changes",
    "user_state",
)


def erasure_tables(c):
    if not c.postgres:
        return ERASURE_TABLES
    position = ERASURE_TABLES.index("chunks")
    return ERASURE_TABLES[:position] + ("knowledge_vectors",) + ERASURE_TABLES[position:]


def check_erasure_schema(c):
    # One round trip. WHERE 1=0 resolves relations/columns without reading data.
    statements = [f"SELECT user_id FROM {table} WHERE 1=0" for table in erasure_tables(c)]
    statements.extend(
        (
            "SELECT id FROM users WHERE 1=0",
            "SELECT subject FROM quota_counters WHERE 1=0",
            "SELECT user_id FROM jobs WHERE 1=0 AND kind=''",
            "SELECT user_id FROM account_erasure WHERE 1=0 AND status='' AND completed_at IS NULL",
        )
    )
    c.execute(" UNION ALL ".join(statements)).fetchall()


def check_server_schema():
    """Read-only startup check; never initialize or migrate the database."""
    from app.runtime import node_role

    if node_role() != "server":
        return
    with db(read_only=True, initialize=False) as c:
        if c.postgres:
            directory = Path(__file__).resolve().parent.parent / "supabase" / "migrations"
            expected = {p.name for p in directory.glob("*.sql")}
            if not expected:
                raise RuntimeError("Database migration files are missing from this build")
            installed = {
                row["name"]
                for row in c.execute("SELECT name FROM public.knowly_migrations").fetchall()
            }
            if not expected <= installed:
                raise RuntimeError("Database migrations are missing; run deployment preflight")
        check_erasure_schema(c)
