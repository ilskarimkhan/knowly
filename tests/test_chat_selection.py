import unittest
from datetime import datetime, timedelta, timezone

from app.chat_selection import Message, select

NOW = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
RULES = {
    "1": {"chat_id": "1", "topic": "study", "match_all": True},
    "2": {"chat_id": "2", "topic": "work", "include": ["срок"], "exclude": ["секрет"]},
}


def msg(chat, ident, text, hours=0, reply=None, outgoing=False):
    return Message(chat, ident, NOW - timedelta(hours=hours), text, outgoing, reply)


class ChatSelectionTests(unittest.TestCase):
    def test_only_selected_chats_and_recent_messages(self):
        result = select(
            [msg("1", 1, "сегодня"), msg("1", 2, "старое", 25), msg("3", 3, "чужое")],
            rules=RULES,
            now=NOW,
        )
        self.assertEqual([(item.chat_id, item.message_id) for item in result], [("1", 1)])
        self.assertEqual(select([msg("1", 4, "будущее", -1)], rules=RULES, now=NOW), [])
        self.assertEqual(
            len(select([msg("1", 2, "старое", 25)], rules=RULES, now=NOW, window_hours=48)), 1
        )

    def test_context_requires_same_chat_time_direction_and_exclusions(self):
        events = [
            msg("2", 1, "Перенос занятия", 2),
            msg("2", 2, "срок в пятницу", 1, reply=1),
            msg("2", 3, "секрет", 2),
            msg("2", 4, "срок завтра", 1, reply=3),
            msg("2", 5, "срок потом", 1, reply=7),
            msg("1", 7, "другой чат", 2),
            msg("2", 8, "старый", 30),
            msg("2", 9, "срок перенесен", 1, reply=8),
            msg("2", 10, "исходящий", 2, outgoing=True),
            msg("2", 11, "срок на завтра", 1, reply=10),
        ]
        candidates = {
            x.message_id: x for x in select(events, rules=RULES, now=NOW) if x.chat_id == "2"
        }
        self.assertEqual(candidates[2].context_ids, (1,))
        for ident in (4, 5, 9, 11):
            self.assertEqual(candidates[ident].context_ids, ())
        self.assertEqual(candidates[2].reasons, ("reply_context",))

    def test_noise_is_visible_but_lower_priority_and_no_fact_claims(self):
        events = [
            msg("1", 1, "Задание к пятнице", 3),
            msg("1", 2, "Ок", 2),
            msg("1", 3, "Задание к пятнице", 1),
        ]
        items = select(events, rules=RULES, now=NOW)
        self.assertEqual([item.message_id for item in items], [1, 3, 2])
        self.assertEqual(items[1].reasons, ("repeated_text",))
        self.assertEqual(items[2].reasons, ("short_acknowledgement",))
        self.assertEqual({item.priority for item in items}, {"normal", "low"})

    def test_reply_inherits_parent_match_without_unrelated_conversation(self):
        events = [
            msg("2", 1, "Срок сдачи в четверг", 2),
            msg("2", 2, "Перенесли на пятницу", 1, reply=1),
            msg("2", 3, "Без связи с темой", 1),
            msg("2", 4, "Подробности без ключа", 1, reply=2),
        ]
        items = {item.message_id: item for item in select(events, rules=RULES, now=NOW)}
        self.assertEqual(set(items), {1, 2})
        self.assertEqual(items[2].context_ids, (1,))
        self.assertIn("reply_to_matching_message", items[2].reasons)

    def test_ambiguous_identity_and_bad_bounds_rejected(self):
        with self.assertRaises(ValueError):
            select([msg("1", 1, "a"), msg("1", 1, "b")], rules=RULES, now=NOW)
        with self.assertRaises(ValueError):
            select([], rules=RULES, now=NOW.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            select([], rules=RULES, now=NOW, window_hours=169)
        with self.assertRaises(ValueError):
            select([], rules={"99": RULES["1"]}, now=NOW)
        with self.assertRaises(ValueError):
            select([msg("1", i + 1, "a") for i in range(501)], rules=RULES, now=NOW)


if __name__ == "__main__":
    unittest.main()
