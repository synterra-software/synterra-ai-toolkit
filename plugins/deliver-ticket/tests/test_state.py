import json
import os
import unittest
from pathlib import Path

import helpers
from dt import config, state


def new(session="session-1"):
    return state.new("taplo", "TAPLO-1", "Title", "https://jira/TAPLO-1", session, "someone")


def path(st):
    return config.ticket_dir(st["project"], st["ticket"]) / "state.json"


def backup(st):
    return config.ticket_dir(st["project"], st["ticket"]) / "state.json.bak"


class StageTest(helpers.HomeTestCase):
    def test_advance_one_step_only(self):
        st = new()
        state.advance(st, "tests")
        self.assertEqual(st["stage"], "tests")
        with self.assertRaises(state.StateError):
            state.advance(st, "verify")

    def test_finish_and_resume_returns_to_previous_stage(self):
        st = new()
        state.advance(st, "tests")
        state.finish(st, "needs_clarification")
        self.assertEqual(st["previous_stage"], "tests")
        state.resume(st, "session-2")
        self.assertEqual((st["stage"], st["session"]), ("tests", "session-2"))

    def test_resume_after_crash_keeps_stage(self):
        st = new()
        state.advance(st, "tests")
        state.resume(st, "session-2")
        self.assertEqual((st["stage"], st["session"]), ("tests", "session-2"))

    def test_second_finish_keeps_the_working_stage(self):
        st = new()
        state.advance(st, "tests")
        state.finish(st, "blocked")
        state.finish(st, "cancelled")
        self.assertEqual((st["stage"], st["previous_stage"]), ("cancelled", "tests"))

    def test_ready_is_reached_only_by_advance_and_is_final(self):
        st = new()
        with self.assertRaises(state.StateError):
            state.finish(st, "ready")
        st["stage"] = "ci"
        state.advance(st, "ready")
        with self.assertRaises(state.StateError):
            state.resume(st, "s2")
        with self.assertRaises(state.StateError):
            state.finish(st, "cancelled")

    def test_stopped_ticket_cannot_move(self):
        st = new()
        state.finish(st, "blocked")
        with self.assertRaises(state.StateError):
            state.advance(st, "tests")
        with self.assertRaises(state.StateError):
            state.back(st, "start")

    def test_back_only_to_earlier_stage(self):
        st = new()
        st["stage"] = "review"
        state.back(st, "tests")
        self.assertEqual(st["stage"], "tests")
        with self.assertRaises(state.StateError):
            state.back(st, "ci")


class StorageTest(helpers.HomeTestCase):
    def test_missing_state_is_none(self):
        self.assertIsNone(state.load("taplo", "TAPLO-1"))

    def test_save_counts_revisions(self):
        st = new()
        state.save(st)
        state.save(st)
        loaded = state.load("taplo", "TAPLO-1")
        self.assertEqual(loaded["revision"], 2)
        self.assertGreater(loaded["updated"], 0)

    def test_truncated_file_recovers_from_backup(self):
        st = new()
        state.save(st)
        st["title"] = "v2"
        state.save(st)
        path(st).write_text('{"ver')
        self.assertEqual(state.load("taplo", "TAPLO-1")["revision"], 1)

    def test_saving_after_recovery_keeps_the_good_backup(self):
        st = new()
        state.save(st)
        state.save(st)
        path(st).write_text('{"ver')
        state.save(state.load("taplo", "TAPLO-1"))
        self.assertEqual(json.loads(backup(st).read_text())["revision"], 1)

    def test_both_copies_broken_is_an_error_not_a_fresh_start(self):
        st = new()
        state.save(st)
        state.save(st)
        path(st).write_text("")
        backup(st).write_text("")
        with self.assertRaises(state.StateError):
            state.load("taplo", "TAPLO-1")

    def test_first_save_broken_without_backup_is_an_error(self):
        st = new()
        state.save(st)
        path(st).write_text("")
        with self.assertRaises(state.StateError):
            state.load("taplo", "TAPLO-1")

    def test_find_by_session_ignores_other_sessions(self):
        st = new(session="a")
        state.save(st)
        self.assertEqual(state.find_by_session("a")["ticket"], "TAPLO-1")
        self.assertIsNone(state.find_by_session("b"))
        self.assertIsNone(state.find_by_session(""))

    def test_find_by_session_survives_another_broken_ticket(self):
        st = new(session="a")
        state.save(st)
        broken = config.ticket_dir("taplo", "TAPLO-2")
        broken.mkdir(parents=True)
        (broken / "state.json").write_text("{")
        self.assertEqual(state.find_by_session("a")["ticket"], "TAPLO-1")

    def test_only_one_command_holds_the_ticket(self):
        with state.lock("taplo", "TAPLO-1"):
            with self.assertRaises(state.StateError):
                with state.lock("taplo", "TAPLO-1"):
                    self.fail("second lock must not be granted")
        with state.lock("taplo", "TAPLO-1"):
            pass


class ConfigTest(helpers.HomeTestCase):
    def test_home_defaults_to_user_folder(self):
        del os.environ["DELIVER_HOME"]
        self.assertEqual(config.home(), Path.home() / ".deliver-ticket")

    def test_project_is_found_by_ticket_key(self):
        self.assertEqual(config.project_for("TAPLO-100")["name"], "taplo")

    def test_bad_or_unknown_ticket_is_refused(self):
        for ticket in ("taplo100", "TAPLO-1; rm", "TAPLO-01", "../TAPLO-1", "OTHER-1", "TAPLO-1\n"):
            with self.assertRaises(config.ConfigError):
                config.project_for(ticket)

    def test_personal_config_is_optional(self):
        self.assertEqual(config.personal(), {})
        (self.home / "config.json").write_text('{"plan": "max"}')
        self.assertEqual(config.personal(), {"plan": "max"})

    def test_taplo_allows_only_two_transitions(self):
        self.assertEqual(
            config.load_project("taplo")["jira"]["transitions"],
            {"in_progress": {"id": "21", "status": "10895"}, "in_review": {"id": "3", "status": "10930"}},
        )


if __name__ == "__main__":
    unittest.main()
