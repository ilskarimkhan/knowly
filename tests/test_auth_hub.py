"""tests/test_auth_hub.py - Tests for Account Ecosystem & Auth Hub (Phase 4).

Verifies:
  1. OAuth 2.0 PKCE generation (code_verifier and S256 code_challenge).
  2. Multi-provider authorization flow (Google Workspace, Notion, GitHub).
  3. Token encryption at rest (AES-GCM / Fernet) and zero token leakage in chat.
  4. Google Workspace Connector (Calendar events, Google Docs, Gmail draft).
  5. Notion & GitHub Connectors (Notion page export, FSRS sync, GitHub repo & file access).
  6. Chat intent parsing and execution for integrations.
  7. API routes: start, callback, integrations list, disconnect.
"""

import hashlib
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.auth_hub import (
    complete_oauth_flow,
    disconnect_user_integration,
    generate_pkce_pair,
    get_integration_token,
    list_user_integrations,
    start_oauth_flow,
)
from app.chat_actions import execute_chat_action, parse_task_intent
from app.db import db
from app.google_connector import (
    GoogleNotConnectedError,
    create_gmail_draft,
    create_google_calendar_event,
    create_google_doc,
    is_google_connected,
    list_google_calendar_events,
)
from app.main import app
from app.notion_github_connector import (
    GitHubNotConnectedError,
    NotionNotConnectedError,
    export_notes_to_notion,
    get_github_file,
    is_github_connected,
    is_notion_connected,
    list_github_repositories,
    sync_fsrs_cards_to_notion,
)


class TestAuthHub(unittest.TestCase):
    def setUp(self):
        if not os.getenv("KNOWLY_ENCRYPTION_KEY"):
            os.environ["KNOWLY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

        self.user = f"user_{uuid4().hex[:8]}"
        with db(write=True) as c:
            c.execute(
                "INSERT INTO user_state (user_id, revision) VALUES (?, 0) ON CONFLICT(user_id) DO NOTHING",
                (self.user,),
            )

    def test_pkce_generation(self):
        """Checks RFC 7636 PKCE pair generation."""
        verifier, challenge = generate_pkce_pair()
        self.assertGreaterEqual(len(verifier), 64)
        self.assertGreaterEqual(len(challenge), 40)
        # Challenge must be base64url of SHA-256 of verifier
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        import base64

        expected = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        self.assertEqual(challenge, expected)

    def test_start_oauth_flow(self):
        """Checks session creation and authorization URL generation for Google and Notion."""
        with db(write=True) as c:
            res_g = start_oauth_flow(c, self.user, "google")
            self.assertEqual(res_g["provider"], "google")
            self.assertIn("code_challenge=", res_g["auth_url"])
            self.assertIn("code_challenge_method=S256", res_g["auth_url"])
            self.assertIn("state=", res_g["auth_url"])

            # Verify session row in database
            session_row = c.execute(
                "SELECT * FROM auth_hub_sessions WHERE id=?", (res_g["session_id"],)
            ).fetchone()
            self.assertIsNotNone(session_row)
            self.assertEqual(session_row["user_id"], self.user)
            self.assertEqual(session_row["provider"], "google")

            # Check Notion start
            res_n = start_oauth_flow(c, self.user, "notion")
            self.assertEqual(res_n["provider"], "notion")
            self.assertIn("api.notion.com", res_n["auth_url"])

    def test_complete_oauth_flow_and_token_storage(self):
        """Checks callback completion, token AES-GCM encryption, and session cleanup."""
        with db(write=True) as c:
            start_info = start_oauth_flow(c, self.user, "github")
            state = start_info["state"]

            # Complete with mock token
            mock_tokens = {
                "access_token": "gho_mock_access_token_12345",
                "token_type": "bearer",
                "scope": "read:user,repo",
                "account_label": "student_coder",
            }
            res = complete_oauth_flow(
                c, provider="github", code="test_code", state=state, mock_token_data=mock_tokens
            )
            self.assertEqual(res["status"], "connected")
            self.assertEqual(res["account_label"], "student_coder")

            # Verify token is encrypted in auth_hub_accounts
            acc_row = c.execute(
                "SELECT * FROM auth_hub_accounts WHERE user_id=? AND provider='github'",
                (self.user,),
            ).fetchone()
            self.assertIsNotNone(acc_row)
            self.assertNotEqual(acc_row["ciphertext"], "gho_mock_access_token_12345")
            self.assertNotIn("gho_mock_access_token_12345", acc_row["ciphertext"])

            # Verify token retrieval decrypts properly
            decrypted = get_integration_token(c, self.user, "github")
            self.assertIsNotNone(decrypted)
            self.assertEqual(decrypted["access_token"], "gho_mock_access_token_12345")

            # Verify session is cleaned up
            session_row = c.execute(
                "SELECT * FROM auth_hub_sessions WHERE id=?", (start_info["session_id"],)
            ).fetchone()
            self.assertIsNone(session_row)

    def test_list_and_disconnect_integrations(self):
        """Checks listing integrations and disconnecting."""
        with db(write=True) as c:
            # Initially all disconnected
            items = list_user_integrations(c, self.user)
            self.assertEqual(len(items), 3)
            self.assertTrue(all(i["status"] == "disconnected" for i in items))

            # Connect Google
            s_info = start_oauth_flow(c, self.user, "google")
            complete_oauth_flow(
                c,
                "google",
                "code",
                s_info["state"],
                mock_token_data={
                    "access_token": "g_tok_123",
                    "account_label": "student@knowly.edu",
                },
            )

            items_after = list_user_integrations(c, self.user)
            g_item = next(i for i in items_after if i["provider"] == "google")
            self.assertEqual(g_item["status"], "connected")
            self.assertEqual(g_item["account_label"], "student@knowly.edu")

            # Disconnect
            disc = disconnect_user_integration(c, self.user, "google")
            self.assertEqual(disc["status"], "disconnected")

            items_final = list_user_integrations(c, self.user)
            g_final = next(i for i in items_final if i["provider"] == "google")
            self.assertEqual(g_final["status"], "disconnected")

    def test_google_connector(self):
        """Checks Google Calendar, Google Docs, and Gmail draft functionality."""
        with db(write=True) as c:
            # When disconnected, should raise error
            self.assertFalse(is_google_connected(c, self.user))
            with self.assertRaises(GoogleNotConnectedError):
                list_google_calendar_events(c, self.user)

            # Connect Google
            s_info = start_oauth_flow(c, self.user, "google")
            complete_oauth_flow(
                c,
                "google",
                "code",
                s_info["state"],
                mock_token_data={"access_token": "ya29.mock_tok"},
            )
            self.assertTrue(is_google_connected(c, self.user))

            # Test Calendar Events
            events = list_google_calendar_events(c, self.user)
            self.assertIsInstance(events, list)
            self.assertGreaterEqual(len(events), 1)

            # Test Create Event
            now = datetime.now(timezone.utc)
            evt = create_google_calendar_event(
                c,
                self.user,
                title="Подготовка к олимпиаде",
                start_time=now,
                duration_minutes=45,
                subject="Физика",
            )
            self.assertEqual(evt["status"], "created")
            self.assertIn("Подготовка к олимпиаде", evt["summary"])

            # Test Create Google Doc
            doc = create_google_doc(
                c, self.user, "Кинематика конспект", "# Кинематика\n$v = v_0 + at$"
            )
            self.assertEqual(doc["status"], "created")
            self.assertIn("docs.google.com/document/d/", doc["url"])

            # Test Create Gmail Draft
            draft = create_gmail_draft(
                c,
                self.user,
                to_email="prof@university.edu",
                subject="Вопрос по формуле",
                body_markdown="Здравствуйте! Подскажите, пожалуйста...",
            )
            self.assertEqual(draft["status"], "draft_created")
            self.assertEqual(draft["to"], "prof@university.edu")

    def test_notion_github_connector(self):
        """Checks Notion and GitHub connectors."""
        with db(write=True) as c:
            # Check not connected guards
            self.assertFalse(is_notion_connected(c, self.user))
            with self.assertRaises(NotionNotConnectedError):
                export_notes_to_notion(c, self.user, "Тест", "Текст")

            self.assertFalse(is_github_connected(c, self.user))
            with self.assertRaises(GitHubNotConnectedError):
                list_github_repositories(c, self.user)

            # Connect Notion
            s_notion = start_oauth_flow(c, self.user, "notion")
            complete_oauth_flow(
                c,
                "notion",
                "code",
                s_notion["state"],
                mock_token_data={"access_token": "secret_mock_notion"},
            )
            self.assertTrue(is_notion_connected(c, self.user))

            notion_page = export_notes_to_notion(
                c, self.user, "Законы Ньютона", "## Первый закон\n- $F = ma$"
            )
            self.assertEqual(notion_page["status"], "exported")
            self.assertIn("notion.so", notion_page["url"])

            fsrs_sync = sync_fsrs_cards_to_notion(
                c, self.user, [{"id": "c1", "q": "Второй закон Ньютона"}]
            )
            self.assertEqual(fsrs_sync["status"], "synced")
            self.assertEqual(fsrs_sync["synced_count"], 1)

            # Connect GitHub
            s_gh = start_oauth_flow(c, self.user, "github")
            complete_oauth_flow(
                c,
                "github",
                "code",
                s_gh["state"],
                mock_token_data={"access_token": "gho_mock_github"},
            )
            self.assertTrue(is_github_connected(c, self.user))

            repos = list_github_repositories(c, self.user)
            self.assertIsInstance(repos, list)
            self.assertGreaterEqual(len(repos), 1)

            file_info = get_github_file(
                c, self.user, "student/physics-simulations", "simulation.py"
            )
            self.assertIn("content", file_info)
            self.assertEqual(file_info["file_path"], "simulation.py")

    def test_chat_action_integration_intents(self):
        """Checks integration intent parsing and execution in chat."""
        # 1. Parsing connect intent
        int_hub = parse_task_intent("Покажи интеграции", user_id=self.user)
        self.assertIsNotNone(int_hub)
        self.assertEqual(int_hub["action"], "integration")

        int_google = parse_task_intent("Подключи Google Calendar", user_id=self.user)
        self.assertIsNotNone(int_google)
        self.assertEqual(int_google["action"], "integration")
        self.assertEqual(int_google["target"], "google")

        int_repos = parse_task_intent("Покажи мои репозитории на гитхабе", user_id=self.user)
        self.assertIsNotNone(int_repos)
        self.assertEqual(int_repos["action"], "integration")
        self.assertTrue(int_repos["is_list_repos"])

        # 2. Execution when disconnected: should prompt secure Webview link, no tokens
        with db(write=True) as c:
            res = execute_chat_action(c, self.user, "Экспортируй конспект в Google Docs")
            self.assertIsNotNone(res)
            self.assertEqual(res["action"], "integration")
            self.assertIn("не подключен", res["text"])
            self.assertIn("OAuth 2.0 PKCE", res["text"])

            # Connect Google, then export
            s_g = start_oauth_flow(c, self.user, "google")
            complete_oauth_flow(
                c, "google", "code", s_g["state"], mock_token_data={"access_token": "tok"}
            )

            # Add sample document
            doc_id = str(uuid4())
            c.execute(
                "INSERT INTO documents (id, user_id, name, kind, preview, text) VALUES (?, ?, 'Конспект по оптике', 'notes', '{}', 'Текст конспекта')",
                (doc_id, self.user),
            )

            res_connected = execute_chat_action(c, self.user, "Экспортируй конспект в Google Docs")
            self.assertIsNotNone(res_connected)
            self.assertIn("успешно экспортирован", res_connected["text"])
            self.assertIn("docs.google.com", res_connected["text"])

    def test_api_routes(self):
        """Checks HTTP API endpoints for Auth Hub."""
        token = f"tok_{self.user}"
        digest = hashlib.sha256(token.encode()).hexdigest()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users (id, token_hash) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash",
                (self.user, digest),
            )
        headers = {"Authorization": f"Bearer {token}"}
        client = TestClient(app)

        with patch.dict(os.environ, {"KNOWLY_OAUTH_ALLOW_MOCK": "1"}, clear=False):
            # 1. Start route
            resp = client.get("/api/auth/google/start", headers=headers)
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertIn("auth_url", data)
            self.assertIn("state", data)
            state = data["state"]

            # 2. Callback route
            resp_cb = client.get(f"/api/auth/google/callback?code=mock_code&state={state}")
            self.assertEqual(resp_cb.status_code, 200)
            self.assertIn("text/html", resp_cb.headers["content-type"])
            self.assertIn("Подключение успешно", resp_cb.text)

            # 3. Integrations status route
            resp_list = client.get("/api/auth/integrations", headers=headers)
            self.assertEqual(resp_list.status_code, 200)
            ints = resp_list.json()["integrations"]
            g_item = next(i for i in ints if i["provider"] == "google")
            self.assertEqual(g_item["status"], "connected")

            # 4. Disconnect route
            resp_disc = client.post(
                "/api/auth/integrations/disconnect",
                json={"provider": "google"},
                headers=headers,
            )
            self.assertEqual(resp_disc.status_code, 200)
            self.assertEqual(resp_disc.json()["status"], "disconnected")


if __name__ == "__main__":
    unittest.main()
