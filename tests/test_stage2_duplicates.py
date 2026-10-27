"""A suggestion is account scoped and never changes either task."""

import unittest

from app.db import db
from app.duplicates import suggestions
from app.models import Task
from app.service import add_task
from tests import test_stage1_privacy as privacy_fixture


class DuplicateSuggestions(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = privacy_fixture.Stage1Privacy.asyncSetUp
    asyncTearDown = privacy_fixture.Stage1Privacy.asyncTearDown
    make_document = privacy_fixture.Stage1Privacy.make_document

    async def test_suggestions_are_owner_scoped_and_do_not_merge(self):
        value = Task(
            title="Решить квадратные уравнения",
            duration_minutes=30,
            deadline="2030-01-01T18:00:00Z",
        )
        with db(write=True) as c:
            own = add_task(c, self.user, value)
            foreign = add_task(c, self.other, value)
            result = suggestions(
                c, self.user, [{"tool": "create_task", "task": {"title": value.title}}]
            )
            self.assertEqual([item["task_id"] for item in result], [own])
            self.assertNotEqual(own, foreign)
            self.assertEqual(
                c.execute(
                    "SELECT count(*) AS n FROM tasks WHERE user_id=?", (self.user,)
                ).fetchone()["n"],
                1,
            )

    async def test_revoked_source_is_not_suggested(self):
        from app.provenance import add_origins, document_origin

        value = Task(title="Теорема Пифагора", duration_minutes=30, deadline="2030-01-01T18:00:00Z")
        with db(write=True) as c:
            task = add_task(c, self.user, value)
            add_origins(c, self.user, "task", task, [document_origin(self.document)])
            c.execute(
                "UPDATE document_policy SET ai_allowed=0 WHERE document_id=?", (self.document,)
            )
            self.assertEqual(
                suggestions(
                    c, self.user, [{"tool": "create_task", "task": {"title": value.title}}]
                ),
                [],
            )
