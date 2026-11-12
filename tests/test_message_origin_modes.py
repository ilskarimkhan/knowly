"""A new message source cannot inherit AI permission from an existing channel."""

import hashlib
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.db import db
from app.provenance import add_origins, allowed, origins_for
from app.service import extract_message


class MessageOriginModes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user, self.source = str(uuid4()), str(uuid4())
        self.environment = patch.dict(
            os.environ,
            {
                "KNOWLY_DB": self.tmp.name + "/db",
                "DATABASE_URL": "",
                "KNOWLY_NODE_ROLE": "device",
                "KNOWLY_MODE": "cloud",
                "KNOWLY_AUTH_MODE": "local",
            },
            clear=True,
        )
        self.environment.start()
        with db(write=True) as c:
            c.execute(
                "INSERT INTO users VALUES(?,?)",
                (self.user, hashlib.sha256(self.user.encode()).hexdigest()),
            )
            c.execute(
                "INSERT INTO sources VALUES(?,?,?,?)",
                (self.source, self.user, "telegram", '["77"]'),
            )
            c.execute(
                "INSERT INTO source_options VALUES(?,?,?,?)", (self.source, self.user, '["77"]', 1)
            )

    async def asyncTearDown(self):
        self.environment.stop()
        self.tmp.cleanup()

    def message(self, mode):
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?)",
                (ident, self.user, self.source, ident, "private test text"),
            )
            c.execute(
                "INSERT INTO message_details VALUES(?,?,?,?,?,?)",
                (ident, self.user, "77", ident, "2026-11-11T00:00:00Z", mode),
            )
            for scope in ("source", "agent"):
                c.execute(
                    "INSERT INTO origin_authorizations VALUES(?,?,?,?,?,?)",
                    (self.user, "message", ident, scope, 1, 1),
                )
        return ident

    async def test_only_existing_source_modes_can_inherit_channel_or_device_grants(self):
        for role in ("device", "server"):
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": role}):
                for mode in ("source", "agent", "business", "personal", "future_connector", ""):
                    ident = self.message(mode)
                    with db(read_only=True) as c:
                        for scope in ("source", "agent"):
                            origin = [{"kind": "message", "id": ident, "scope": scope}]
                            self.assertEqual(
                                allowed(c, self.user, origin),
                                mode in ("source", "agent"),
                                (role, mode, scope),
                            )
                            self.assertEqual(
                                allowed(c, self.user, origins_for(c, self.user, "message", ident)),
                                mode in ("source", "agent"),
                                (role, mode),
                            )

    async def test_unknown_mode_is_discarded_before_ai(self):
        for role in ("device", "server"):
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": role}):
                ident = self.message("personal")
                model = AsyncMock()
                with patch("app.service.ai.generate", model):
                    self.assertEqual(
                        await extract_message(self.user, ident), {"status": "discarded"}
                    )
                model.assert_not_awaited()

    async def test_derived_source_cannot_hide_a_disallowed_parent(self):
        for role in ("device", "server"):
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": role}):
                parent, child = self.message("personal"), self.message("source")
                with db(write=True) as c:
                    add_origins(
                        c,
                        self.user,
                        "message",
                        child,
                        [{"kind": "message", "id": parent, "scope": "source"}],
                    )
                with db(read_only=True) as c:
                    self.assertFalse(
                        allowed(c, self.user, origins_for(c, self.user, "message", child))
                    )
                model = AsyncMock()
                with patch("app.service.ai.generate", model):
                    self.assertEqual(
                        await extract_message(self.user, child), {"status": "discarded"}
                    )
                model.assert_not_awaited()

    async def test_existing_device_remote_only_authorization_remains_compatible(self):
        ident = str(uuid4())
        with db(write=True) as c:
            c.execute(
                "INSERT INTO origin_authorizations VALUES(?,?,?,?,?,?)",
                (self.user, "message", ident, "source", 1, 1),
            )
        with db(read_only=True) as c:
            self.assertTrue(
                allowed(c, self.user, [{"kind": "message", "id": ident, "scope": "source"}])
            )

    async def test_source_mode_change_is_rechecked_before_model_send(self):
        from app.ai import check_pre_wire_guards

        for role in ("device", "server"):
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": role}):
                ident = self.message("source")

                async def model(*args, message_id=ident, **kwargs):
                    with db(write=True) as c:
                        c.execute(
                            "UPDATE message_details SET mode=? WHERE message_id=?",
                            ("personal", message_id),
                        )
                    check_pre_wire_guards()
                    raise AssertionError("Revoked source reached model transport")

                with patch("app.service.ai.generate", side_effect=model):
                    self.assertEqual(
                        await extract_message(self.user, ident), {"status": "discarded"}
                    )

    async def test_source_mode_change_during_inference_discards_response(self):
        from app.models import Extraction

        for role in ("device", "server"):
            with patch.dict(os.environ, {"KNOWLY_NODE_ROLE": role}):
                ident = self.message("source")

                async def model(*args, message_id=ident, **kwargs):
                    with db(write=True) as c:
                        c.execute(
                            "UPDATE message_details SET mode=? WHERE message_id=?",
                            ("personal", message_id),
                        )
                    return Extraction(tasks=[])

                with patch("app.service.ai.generate", side_effect=model):
                    self.assertEqual(
                        await extract_message(self.user, ident), {"status": "discarded"}
                    )
