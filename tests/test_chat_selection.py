import unittest
from datetime import datetime, timedelta, timezone

from app.chat_selection import Message, review, select

NOW = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
RULES = {
    "1": {"chat_id": "1", "topic": "study", "match_all": True, "max_age_hours": 48},
    "2": {
        "chat_id": "2",
        "topic": "work",
        "include": ["срок"],
        "exclude": ["секрет"],
        "review_unmatched": True,
    },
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
        self.assertEqual(set(items), {1, 2, 4})
        self.assertEqual(items[2].context_ids, (1,))
        self.assertEqual(items[4].context_ids, (1, 2))
        self.assertIn("reply_to_matching_message", items[2].reasons)

    def test_contextual_yes_is_not_demoted_and_cycles_are_bounded(self):
        events = [
            msg("2", 1, "Срок перенесли?", 2),
            msg("2", 2, "Да", 1, reply=1),
            msg("2", 3, "петля", 1, reply=3),
        ]
        items = {item.message_id: item for item in select(events, rules=RULES, now=NOW)}
        self.assertEqual(items[2].priority, "normal")
        self.assertEqual(items[2].context_ids, (1,))
        self.assertNotIn(3, items)

    def test_context_has_bounded_depth_and_never_crosses_exclusions(self):
        events = [
            msg("2", 1, "срок завтра", 5),
            msg("2", 2, "подробности", 4, reply=1),
            msg("2", 3, "обновление", 3, reply=2),
            msg("2", 4, "новое время", 2, reply=3),
            msg("2", 5, "подтверждение", 1, reply=4),
            msg("2", 6, "секрет", 4, reply=1),
            msg("2", 7, "переход", 1, reply=6),
        ]
        items = {item.message_id: item for item in select(events, rules=RULES, now=NOW)}
        self.assertEqual(items[4].context_ids, (1, 2, 3))
        self.assertNotIn(5, items)
        self.assertNotIn(7, items)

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
        with self.assertRaises(ValueError):
            review([msg("1", 1, "a", reply=[])], rules=RULES, now=NOW)
        with self.assertRaises(ValueError):
            review([msg("1", [], "a")], rules=RULES, now=NOW)

    def test_review_shows_allowed_unmatched_but_never_excluded_or_stale(self):
        events = [
            msg("2", 1, "срок в пятницу", 1),
            msg("2", 2, "возможно, важное без ключевого слова", 2),
            msg("2", 3, "секретный текст", 1),
            msg("2", 4, "давнее сообщение", 25),
            msg("3", 5, "невыбранный чат", 1),
            msg("2", 6, "исходящее сообщение", 1, outgoing=True),
        ]
        result = review(events, rules=RULES, now=NOW)
        self.assertEqual([x.message_id for x in result["normal"]["items"]], [1])
        self.assertEqual([x.message_id for x in result["unmatched"]["items"]], [2])
        self.assertEqual(result["unmatched"]["items"][0].reasons, ("no_match",))
        self.assertEqual(sum(group["total"] for group in result.values()), 2)

    def test_review_reports_overflow_for_each_category(self):
        events = [msg("1", 1, "задание", 4), msg("1", 2, "ок", 3)]
        events += [msg("2", 3 + i, f"без ключа {i}", i) for i in range(3)]
        result = review(events, rules=RULES, now=NOW, limit=1)
        self.assertEqual(result["normal"]["total"], 1)
        self.assertEqual(result["low"]["total"], 1)
        self.assertEqual(result["unmatched"]["total"], 3)
        self.assertEqual(result["unmatched"]["omitted"], 2)
        self.assertEqual(len(result["unmatched"]["items"]), 1)
        self.assertEqual(select(events, rules=RULES, now=NOW, limit=1), result["normal"]["items"])

    def test_per_chat_age_limit_applies_to_all_categories_and_context(self):
        rules = {
            "1": {"chat_id": "1", "topic": "study", "match_all": True, "max_age_hours": 3},
            "2": {
                "chat_id": "2",
                "topic": "work",
                "include": ["срок"],
                "review_unmatched": True,
                "max_age_hours": 1,
            },
        }
        events = [
            msg("1", 1, "свежее для чата 1", hours=2),
            msg("1", 2, "слишком старое для чата 1", hours=3),
            msg("2", 3, "срок старый", hours=2),
            msg("2", 4, "старый родитель без ключа", hours=1),
            msg("2", 5, "срок свежий", hours=0, reply=4),
            msg("2", 6, "свежее без ключа", hours=0),
        ]
        result = review(events, rules=rules, now=NOW, window_hours=48)
        self.assertEqual({item.message_id for item in result["normal"]["items"]}, {1, 5})
        self.assertEqual(result["unmatched"]["total"], 1)
        self.assertEqual(result["unmatched"]["items"][0].message_id, 6)
        self.assertEqual(
            next(x for x in result["normal"]["items"] if x.message_id == 5).context_ids, ()
        )
        # A narrower request window remains authoritative even for a long-lived chat.
        narrow = review(events, rules=rules, now=NOW, window_hours=1)
        self.assertNotIn(1, [item.message_id for item in narrow["normal"]["items"]])

    def test_unmatched_content_and_context_require_per_chat_opt_in(self):
        rules = {
            "2": {
                "chat_id": "2",
                "topic": "work",
                "include": ["срок"],
                "review_unmatched": False,
            }
        }
        events = [
            msg("2", 1, "вопрос без ключа", hours=2),
            msg("2", 2, "срок завтра", hours=1, reply=1),
            msg("2", 3, "да", hours=0, reply=2),
        ]
        denied = review(events, rules=rules, now=NOW)
        self.assertEqual(denied["unmatched"]["total"], 0)
        self.assertEqual([item.message_id for item in denied["normal"]["items"]], [2])
        self.assertEqual(denied["normal"]["items"][0].context_ids, ())

        rules["2"]["review_unmatched"] = True
        allowed = review(events, rules=rules, now=NOW)
        candidates = {item.message_id: item for item in allowed["normal"]["items"]}
        self.assertEqual(candidates[2].context_ids, (1,))
        self.assertEqual(candidates[3].context_ids, (1, 2))
        self.assertEqual([item.message_id for item in allowed["unmatched"]["items"]], [1])

    def test_recompute_after_parent_edit_or_deletion_removes_inherited_context(self):
        original = [msg("2", 1, "срок завтра", 2), msg("2", 2, "перенесли", 1, reply=1)]
        self.assertEqual({x.message_id for x in select(original, rules=RULES, now=NOW)}, {1, 2})
        edited = [msg("2", 1, "другой разговор", 2), original[1]]
        after_edit = review(edited, rules=RULES, now=NOW)
        self.assertEqual(after_edit["normal"]["total"], 0)
        self.assertEqual({x.message_id for x in after_edit["unmatched"]["items"]}, {1, 2})
        after_delete = review([original[1]], rules=RULES, now=NOW)
        self.assertEqual(after_delete["normal"]["total"], 0)
        self.assertEqual(after_delete["unmatched"]["items"][0].message_id, 2)


if __name__ == "__main__":
    unittest.main()
