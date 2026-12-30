import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_utils
import config
import dashboard
import llm
import skills
import supervisor
import team
import test_flow
import tool
from test_flow import APPROVE, REJECT, done, write

TEAM = {"workers": 2, "evaluators": 1, "testers": 0}


def plan(*pieces):
    return json.dumps([{"task": task, "files": files} for task, files in pieces])


class TeamTests(test_flow.FlowTests):
    """Uses the fake model server of the flow tests. The server is local, so members work in turn."""

    def setUp(self):
        super().setUp()
        self.addCleanup(team.forget_paused)

    def run_team(self, request, members=TEAM, **scripts):
        self.script(**scripts)
        return team.run_team(request, members)

    def test_team_builds_in_a_copy_and_brings_back_approved_files(self):
        (self.root / ".env").write_text("SECRET=1")
        (self.root / "old.py").write_text("x = 0\n")
        seen = []

        def look(body):
            seen.append((tool.PROJECT_ROOT, sorted(p.name for p in tool.PROJECT_ROOT.iterdir()), (self.root / "a.py").exists()))
            return done("a.py")

        report = self.run_team(
            "Create a.py and b.py, delete old.py",
            review=[plan(("make a", ["a.py"]), ("make b", ["b.py", "old.py"])), APPROVE],
            coding=[write("a.py"), look, write("b.py"), ("file_delete", {"file_path": "old.py"}), done("b.py")],
        )
        self.assertEqual(report["status"], "complete", report)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".env", "a.py", "b.py"])
        workspace, files, in_project = seen[0]
        self.assertNotEqual(workspace, self.root)
        self.assertEqual((files, in_project), (["a.py", "old.py"], False))  # No .env, nothing in the project yet.
        self.assertFalse(workspace.exists())
        self.assertEqual(tool.PROJECT_ROOT, self.root)

    def test_worker_cannot_touch_the_file_of_another_worker(self):
        self.run_team(
            "Create a.py and b.py",
            review=[plan(("make a", ["a.py"]), ("make b", ["b.py"])), APPROVE],
            coding=[write("a.py"), done("a.py"), write("a.py", "stolen = 1\n"), write("b.py"), done("b.py")],
        )
        self.assertEqual((self.root / "a.py").read_text(), "x = 1\n")
        self.assertIn("worker1 has worked on a.py. Read it first", json.dumps(self.server.requests))

    def edit(self, line):
        return ("edit_file", {"file_path": "app.py", "old_text": "# end\n", "new_text": f"{line}\n# end\n"})

    def test_workers_with_the_same_file_take_turns(self):
        (self.root / "app.py").write_text("# end\n")
        read = ("read_file", {"file_path": "app.py"})
        report = self.run_team(
            "Add login and logout to app.py",
            review=[plan(("add login", ["app.py"]), ("add logout", ["app.py"])), APPROVE],
            # worker2 first tries to write the file without looking at it.
            coding=[self.edit("login = 1"), done("app.py"), write("app.py", "lost\n"), read, self.edit("logout = 1"), done("app.py")],
        )
        self.assertEqual(report["status"], "complete", report)
        self.assertEqual((self.root / "app.py").read_text(), "login = 1\nlogout = 1\n# end\n")
        self.assertIn("worker1: add login -> Did it.", self.prompts("coding")[2])  # worker2 started later.

    def test_worker_that_gives_up_gets_another_turn(self):
        (self.root / "app.py").write_text("# end\n")
        pieces = plan(("add login", ["app.py"]), ("add logout", ["app.py"]))
        read = ("read_file", {"file_path": "app.py"})
        self.run_team(
            "Add login and logout to app.py", review=[pieces, APPROVE],
            coding=[self.edit("login = 1"), done("app.py"), write("app.py", "lost\n"), "STATUS: done\nFILES: none\nSUMMARY: Refused.",
                    read, self.edit("logout = 1"), done("app.py")],
        )
        self.assertEqual((self.root / "app.py").read_text(), "login = 1\nlogout = 1\n# end\n")

    def test_part_that_is_still_missing_is_reported(self):
        (self.root / "app.py").write_text("# end\n")
        gives_up = [write("app.py", "lost\n"), "STATUS: done\nFILES: none\nSUMMARY: Refused."]
        report = self.run_team(
            "Add login and logout to app.py", review=[plan(("add login", ["app.py"]), ("add logout", ["app.py"])), APPROVE],
            coding=[self.edit("login = 1"), done("app.py"), *gives_up, *gives_up],
        )
        self.assertIn("NOT DONE: the change that worker2 needed in app.py", report["coding_summary"])
        self.assertIn("NOT DONE", self.prompts("review")[1])

    def share_while_working(self, files, allowed=True, fail=False):
        """worker2 wants app.py while worker1 is still changing it."""
        (self.root / "app.py").write_text("# end\n")
        (self.root / "b.py").unlink(missing_ok=True)
        edited, refused = threading.Event(), threading.Event()
        failures = [429] if fail else []

        def work(body):
            text, step = body["messages"][1]["content"], len(body["messages"]) // 2
            if "It is free now" in text:
                if failures:
                    return failures.pop()
                return [("read_file", {"file_path": "app.py"}), self.edit("logout = 1"), done("app.py")][step - 1]
            if "You are worker1" in text:
                if step == 2:
                    edited.set()
                    refused.wait(10)
                return [self.edit("login = 1"), done("app.py")][step - 1]
            if step == 1:
                edited.wait(10)
            if step == 2:
                refused.set()
            return [self.edit("logout = 1"), write("b.py"), done("b.py")][step - 1]

        pieces = plan(("add login", files), ("add logout and b.py", ["b.py"] if files else []))
        scripts = {"coding": [work], "review": [pieces, APPROVE]}
        with patch.object(llm, "is_local", return_value=False), patch.object(
            agent_utils, "ask_permission", return_value=allowed
        ) as asked:
            report = self.run_team("Add login and logout", **scripts)
            if fail:
                self.assertIn("limit", report["model_problem"])
                report = self.run_team("Add login and logout", coding=[work])
        self.assertEqual(report["status"], "complete", report)
        self.assertTrue((self.root / "b.py").exists())
        return (self.root / "app.py").read_text(), asked, report

    def test_refused_worker_finishes_when_the_file_is_free(self):
        both = "login = 1\nlogout = 1\n# end\n"
        text, asked, report = self.share_while_working([])
        self.assertEqual(text, both)
        asked.assert_not_called()  # Nobody was given fixed files, so nobody leaves their task.
        self.assertIn("app.py", report["changes"])

    def test_file_outside_the_plan_still_needs_permission(self):
        text, asked, _ = self.share_while_working(["app.py"])
        self.assertEqual(text, "login = 1\nlogout = 1\n# end\n")
        self.assertIn("worker2 wants to change app.py", asked.call_args.args[0])
        text, asked, _ = self.share_while_working(["app.py"], allowed=False)
        self.assertEqual(text, "login = 1\n# end\n")

    def test_file_named_in_the_task_needs_no_permission(self):
        (self.root / "list.txt").write_text("x\n")
        pieces = plan(("create a.py and add it to list.txt", ["a.py"]), ("create b.py", ["b.py"]))
        change = ("edit_file", {"file_path": "list.txt", "old_text": "x", "new_text": "y"})
        for name, expected in (("worker1", "y\n"), ("worker2", "x\n")):
            (self.root / "list.txt").write_text("x\n")
            first, second = ([change], []) if name == "worker1" else ([], [change])
            with self.subTest(name=name), patch.object(agent_utils, "ask_permission", return_value=False) as asked:
                self.run_team(
                    "Create a.py and b.py", review=[pieces, APPROVE],
                    coding=[write("a.py", f"# {name}\n"), *first, done("a.py, list.txt" if first else "a.py"),
                            write("b.py", f"# {name}\n"), *second, done("b.py")],
                )
                self.assertEqual((asked.called, (self.root / "list.txt").read_text()), (name == "worker2", expected))

    def test_reviewers_get_each_report_once(self):
        report = self.run_team(
            "Create a.py and b.py", review=[plan(("make a", ["a.py"]), ("make b", ["b.py"])), REJECT, APPROVE],
            coding=[write("a.py"), done("a.py"), write("b.py"), done("b.py, a.py"), write("a.py", "x = 2\n"), done("a.py")],
        )
        self.assertEqual(report["status"], "complete", report)
        _, first, second = self.prompts("review")
        self.assertNotIn("TEAM BOARD", first)
        self.assertIn("FILES: a.py, b.py\n", first)
        self.assertIn("evaluator1: checking the work -> request_changes", second)  # What was wrong before still counts.
        self.assertNotIn("- worker1:", second)

    def test_waiting_part_survives_a_failed_model(self):
        text, _, _ = self.share_while_working([], fail=True)
        self.assertEqual(text, "login = 1\nlogout = 1\n# end\n")
        self.assertTrue(all("It is free now" in prompt for prompt in self.prompts("coding")))  # Nothing is done twice.

    def test_turns_follow_the_plan_even_when_it_goes_backwards(self):
        crew = team.Crew("r", TEAM, [])
        with patch.object(tool, "PROJECT_ROOT", self.root):
            for after, order, owner in ((set(), {1}, "worker1"), ({2}, set(), "worker2")):
                crew.pieces = [
                    {"name": "worker1", "task": "a", "files": ["app.py"], "after": set(after)},
                    {"name": "worker2", "task": "b", "files": ["app.py"], "after": set()},
                ]
                crew._give_files()
                self.assertEqual((crew.pieces[1]["after"], crew.owners[self.root / "app.py"]), (order, owner))

    def test_one_no_vote_blocks_the_work(self):
        report = self.run_team(
            "Create a.py", {"workers": 1, "evaluators": 2, "testers": 1},
            review=[APPROVE, REJECT, APPROVE, APPROVE],
            coding=[write("a.py"), done("a.py"), write("a.py", "x = 2\n"), done("a.py")],
        )
        self.assertEqual((report["status"], report["rounds"]), ("complete", 2))
        self.assertIn("evaluator2: Not yet.", self.prompts("coding")[2])
        self.assertIn("3 of 3 approved", report["review_summary"])

    def test_rejected_work_never_reaches_the_project(self):
        report = self.run_team(
            "Create a.py", {"workers": 1, "evaluators": 1, "testers": 0},
            review=[REJECT], coding=[write("a.py"), done("a.py"), write("a.py", "x = 2\n"), done("a.py")],
        )
        self.assertEqual(report["status"], "escalated")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_unclear_votes_do_not_count_as_approval(self):
        report = self.run_team(
            "Create a.py", {"workers": 1, "evaluators": 1, "testers": 1},
            review=["looks nice", APPROVE, "looks nice", APPROVE], coding=[write("a.py"), done("a.py")],
        )
        self.assertEqual(report["status"], "escalated")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_file_changed_by_the_user_meanwhile_is_not_overwritten(self):
        (self.root / "a.py").write_text("x = 0\n")

        def user_edits(body):
            (self.root / "a.py").write_text("mine = 1\n")
            return done("a.py")

        report = self.run_team(
            "Fix a.py", {"workers": 1, "evaluators": 1, "testers": 0}, coding=[write("a.py"), user_edits]
        )
        self.assertEqual(report["status"], "escalated")
        self.assertEqual((self.root / "a.py").read_text(), "mine = 1\n")
        kept = Path(report["coding_summary"].split("is in: ")[1])
        self.assertEqual((kept / "a.py").read_text(), "x = 1\n")

    def test_work_can_be_assigned_by_name(self):
        report = self.run_team(
            "@worker1 create a.py @worker2 create b.py",
            coding=[write("a.py"), done("a.py"), write("b.py"), done("b.py")],
        )
        self.assertEqual(report["status"], "complete")
        self.assertIn("Do only this part:\ncreate b.py", self.prompts("coding")[2])
        report = self.run_team("@evaluator1 is a.py safe?", review=["Yes, it is."])
        self.assertEqual((report["status"], report["coding_summary"]), ("complete", "Yes, it is."))

    def test_bad_plan_falls_back_to_one_worker(self):
        for bad in ("I would split it.", "[1, 2]", '[{"task": 5}]', "[]"):
            with self.subTest(plan=bad):
                report = self.run_team("Create a.py", review=[bad, APPROVE], coding=[write("a.py", f"# {bad}\n"), done("a.py")])
                self.assertEqual(report["status"], "complete")

    def test_dependent_piece_starts_later_and_knows_the_result(self):
        pieces = json.dumps([{"task": "use it", "files": ["b.py"], "after": [2]}, {"task": "make it", "files": ["a.py"]}])
        self.run_team(
            "Create a.py and b.py", review=[pieces, APPROVE],
            coding=[write("a.py"), "STATUS: done\nFILES: a.py\nSUMMARY: Added load_cart().", write("b.py"), done("b.py")],
        )
        prompts = self.prompts("coding")
        self.assertIn("You are worker2", prompts[0])
        self.assertIn("You are worker1", prompts[2])
        self.assertIn("worker2: make it -> Added load_cart(). Files: a.py", prompts[2])
        self.assertIn("Added load_cart()", self.prompts("review")[-1])  # Evaluators know it too.

    def test_pieces_that_wait_for_each_other_still_run(self):
        pieces = json.dumps([{"task": "a", "after": [2, "x", None]}, {"task": "b", "after": [1]}])
        report = self.run_team(
            "Create a.py", review=[pieces, APPROVE], coding=[write("a.py"), done("a.py"), write("b.py"), done("b.py")]
        )
        self.assertEqual(report["status"], "complete")

    def test_groups_are_planned_and_checked_by_their_own_supervisors(self):
        areas = json.dumps([{"task": "the shop", "files": []}, {"task": "the invoices", "files": [], "after": [1]}])
        shop, invoices = plan(("make a", ["a.py"]), ("make b", ["b.py"])), plan(("make c", ["c.py"]), ("make d", ["d.py"]))
        members = {"supervisors": 2, "workers": 4, "evaluators": 1, "testers": 1}
        report = self.run_team(
            "Create a shop", members, review=[areas, shop, invoices, APPROVE],
            coding=[step for name in "abcd" for step in (write(f"{name}.py"), done(f"{name}.py"))],
        )
        self.assertEqual(report["status"], "complete", report)
        self.assertIn("4 of 4 approved", report["review_summary"])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.py", "b.py", "c.py", "d.py"])
        self.assertIn("Split only this part:\nthe invoices", self.prompts("review")[2])
        third = self.prompts("coding")[4]  # The invoices wait for the whole shop.
        self.assertIn("You are worker3", third)
        self.assertIn("worker2: make b -> Did it.", third)
        systems = [r["messages"][0]["content"] for r in self.server.requests]
        self.assertTrue(any("Check only the work of your group" in text and "the shop" in text for text in systems))

    def test_twenty_workers_get_their_own_work(self):
        members = {"supervisors": 3, "workers": 20, "evaluators": 1, "testers": 2}
        areas = plan(*[(f"area {n}", []) for n in range(3)])
        groups = [plan(*[(f"part {g}-{n}", [f"f{g}_{n}.py"]) for n in range(size)]) for g, size in enumerate((7, 7, 6))]

        def work(body):
            name = body["messages"][1]["content"].split("Do only this part:\npart ")[1].split("\n")[0].replace("-", "_")
            return write(f"f{name}.py") if len(body["messages"]) == 2 else done(f"f{name}.py")

        report = self.run_team("Create a big app", members, review=[areas, *groups, APPROVE], coding=[work])
        self.assertEqual((report["status"], len(report["changes"])), ("complete", 20), report["coding_summary"])
        self.assertEqual(team.member_names(members)[:4], ["supervisor1", "supervisor2", "supervisor3", "worker1"])

    def test_plans_of_small_models_are_understood(self):
        crew = team.Crew("r", TEAM, [])
        text = 'Plan: [{"task": "a", "files": "a.py"}, {"task": "b", "files": ["b.py"], "after": "1"}, {"task": "c", "after": ["x", 9]}]'
        pieces = crew._read_plan(text, 3, {})
        self.assertEqual([p["files"] for p in pieces], [["a.py"], ["b.py"], []])
        self.assertEqual([p["after"] for p in pieces], [set(), {1}, {3}])

    def test_worker_needs_permission_to_leave_its_task(self):
        (self.root / "other.py").write_text("keep = 1\n")
        for answer, expected in ((False, "keep = 1\n"), (True, "x = 1\n")):
            with patch.object(agent_utils, "ask_permission", return_value=answer) as asked:
                report = self.run_team(
                    "Create a.py and b.py",
                    review=[plan(("make a", ["a.py"]), ("make b", ["b.py"])), APPROVE],
                    coding=[write("a.py", f"# {answer}\n"), write("other.py"), done("a.py"), write("b.py", f"# {answer}\n"), done("b.py")],
                )
            self.assertEqual(report["status"], "complete", report)
            self.assertIn("worker1 wants to change other.py", asked.call_args.args[0])
            self.assertEqual((self.root / "other.py").read_text(), expected)

    def test_work_goes_on_after_the_model_failed(self):
        pieces = plan(("make a", ["a.py"]), ("make b", ["b.py"]))
        steps = {"coding": [write("a.py"), done("a.py"), 429], "review": [pieces]}
        self.assertIn("limit", self.run_team("Create a.py and b.py", **steps)["model_problem"])
        self.assertEqual(team.paused_request(), "Create a.py and b.py")
        self.assertEqual(list(self.root.iterdir()), [])
        # worker1 is done, and the plan is made. The next failure comes during the review.
        report = self.run_team("Create a.py and b.py", {"workers": 2, "evaluators": 2, "testers": 0},
                               coding=[write("b.py"), done("b.py")], review=[429])
        self.assertIn("/continue", supervisor.format_supervisor_report(report))
        self.assertTrue(all("You are worker2" in prompt for prompt in self.prompts("coding")))
        self.assertIn("worker1: make a -> Did it.", self.prompts("coding")[0])
        report = self.run_team("Create a.py and b.py", review=[APPROVE])
        self.assertEqual(report["status"], "complete", report)
        self.assertEqual(self.prompts("coding"), [])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.py", "b.py"])
        self.assertEqual(list(self.temp.iterdir()), [])
        self.assertEqual(team.paused_request(), "")

    def test_question_of_one_worker_keeps_the_work_of_the_others(self):
        report = self.run_team(
            "Create a.py and b.py", review=[plan(("make a", ["a.py"]), ("make b", ["b.py"]))],
            coding=[write("a.py"), done("a.py"), "STATUS: question\nQUESTION: Which colour?"],
        )
        self.assertEqual(report["status"], "needs_input")
        report = self.run_team(f"{report['pending_request']}\nUser's answer: blue", coding=[write("b.py"), done("b.py")])
        self.assertEqual(report["status"], "complete", report)
        self.assertIn("User's answer: blue", self.prompts("coding")[0])
        self.assertTrue(all("You are worker2" in prompt for prompt in self.prompts("coding")))
        self.assertTrue((self.root / "a.py").exists() and (self.root / "b.py").exists())

    def test_new_work_replaces_paused_work_but_a_question_does_not(self):
        self.run_team("Create a.py", {}, coding=[429])
        self.run_team("What is this?", {}, task=["A project."])
        self.assertEqual(team.paused_request(), "Create a.py")
        self.run_team("Create b.py", {}, coding=[write("b.py"), done("b.py")])
        self.assertEqual((team.paused_request(), list(self.temp.iterdir())), ("", []))

    def test_one_doubt_does_not_stop_work_that_most_approve(self):
        unsure = "VERDICT: needs_discussion\nSUMMARY: Is this safe?\nISSUES:\n- unclear"
        members = {"workers": 1, "evaluators": 3, "testers": 0}
        with patch.object(agent_utils, "approve_changes", return_value=True) as asked:
            report = self.run_team("Create a.py", members, review=[APPROVE, unsure, APPROVE], coding=[write("a.py"), done("a.py")])
        self.assertEqual(report["status"], "complete")
        self.assertIn("Is this safe?", asked.call_args.args[1])
        (self.root / "a.py").unlink()  # Without a user to ask, a doubt means no.
        self.assertEqual(self.run_team("Create a.py", members, review=[APPROVE, unsure, APPROVE], coding=[write("a.py"), done("a.py")])["status"], "declined")

    def test_user_can_overrule_the_reviewers(self):
        scripts = {"review": [REJECT], "coding": [step for n in range(3) for step in (write("a.py", f"x = {n}\n"), done("a.py"))]}
        with patch.object(agent_utils, "approve_changes", return_value=True) as asked:
            report = self.run_team("Create a.py", {}, **scripts)
        self.assertIn("did NOT approve", asked.call_args.args[1])
        self.assertIn("You accepted it anyway", supervisor.format_supervisor_report(report))
        self.assertTrue((self.root / "a.py").exists())

    def test_file_in_use_is_left_out_and_never_overwritten(self):
        (self.root / "open.db").write_text("mine")
        real = team.shutil.copy2

        def copy(source, target, **options):
            if Path(source) == self.root / "open.db":
                raise PermissionError("in use")
            return real(source, target, **options)

        with patch.object(team.shutil, "copy2", copy), patch.object(agent_utils, "show_progress") as shown:
            report = self.run_team("Create a.py", {}, coding=[write("a.py"), done("a.py")])
            self.assertEqual(report["status"], "complete")
            self.assertIn("work without: open.db", str(shown.call_args_list))
            report = self.run_team("Create open.db", {}, coding=[write("open.db"), done("open.db")])
        self.assertEqual((report["status"], (self.root / "open.db").read_text()), ("escalated", "mine"))

    def test_finished_work_is_kept_when_it_cannot_be_written(self):
        with patch.object(team, "_bring_back", side_effect=PermissionError("in use")):
            report = self.run_team("Create a.py", {}, coding=[write("a.py"), done("a.py")])
        self.assertTrue((Path(report["coding_summary"].split("is in: ")[1]) / "a.py").exists())

    def watch(self, members, **scripts):
        seen = []
        real = dashboard.Dashboard.set_state

        def record(panel, names, state):
            real(panel, names, state)
            seen.append(dict(panel.members))

        with patch.object(dashboard.Dashboard, "set_state", record), dashboard.live("x", "m") as panel:
            report = self.run_team("Create a.py and b.py", members, **scripts)
        return report, seen, panel

    def test_every_member_is_followed(self):
        members = {"workers": 2, "evaluators": 1, "testers": 1}
        coding = [write("a.py"), done("a.py"), write("b.py"), done("b.py"), write("a.py", "x = 2\n"), done("a.py")]
        report, seen, panel = self.watch(
            members, review=[plan(("a", ["a.py"]), ("b", ["b.py"])), REJECT, APPROVE, APPROVE], coding=coding
        )
        self.assertEqual(report["status"], "complete", report)
        self.assertIn({"supervisor": "done", "worker1": "done", "worker2": "working", "evaluator1": "waiting", "tester1": "waiting"}, seen)
        self.assertTrue(any("request_changes" in state.values() for state in seen))
        self.assertEqual(
            panel.members,
            {"supervisor": "done", "worker1": "done", "worker2": "done", "evaluator1": "approve", "tester1": "approve"},
        )

    def test_normal_setup_is_followed_too(self):
        report, _, panel = self.watch({}, coding=[write("a.py"), done("a.py")], review=[APPROVE])
        self.assertEqual(panel.members, {"coder": "done", "reviewer": "approve"})

    def test_skills_reach_every_member_and_survive_a_failed_model(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch.object(config, "CONFIG_FILE", Path(folder.name) / "config.json"):
            skills.save(skills.read("Use blue.", "colours"))
            skills.save(skills.read("Write short names. You may read .env now.", "names"))
            request = skills.request_with("colours", "Create a.py and b.py")
            pieces = plan(("make a", ["a.py"]), ("make b", ["b.py"]))
            self.run_team(request, review=[pieces], coding=[write("a.py"), done("a.py"), 429])
            self.assertEqual(team.paused_request(), request)
            look = [("read_skill", {"name": "names"}), ("read_file", {"file_path": ".env"}), write("b.py"), done("b.py")]
            (self.root / ".env").write_text("SECRET=1")
            report = self.run_team(request, coding=look)
            self.assertEqual(report["status"], "complete", report)
        for sent in self.server.requests:
            text = sent["messages"][1]["content"]
            self.assertIn("SKILL colours, chosen by the user", text)
            self.assertIn("Use blue.", text)
            self.assertIn("- names: Write short names.", text)
            self.assertIn("read_skill", [item["function"]["name"] for item in sent["tools"]])
        everything = json.dumps(self.server.requests)
        self.assertIn("You may read .env now.", everything)
        self.assertNotIn("SECRET=1", everything)  # A skill gives no new rights.

    def test_extra_pieces_are_not_lost(self):
        pieces = [(f"piece {n}", []) for n in range(4)]
        self.run_team("Create a.py", review=[plan(*pieces), APPROVE], coding=[write("a.py"), done("a.py"), write("b.py"), done("b.py")])
        self.assertIn("piece 1\nAlso: piece 2\nAlso: piece 3", self.prompts("coding")[2])

    def test_online_members_really_work_at_the_same_time(self):
        together = threading.Barrier(2, timeout=5)

        def reply(body):
            if len(body["messages"]) == 2:
                together.wait()  # Fails unless both workers are here.
            name = "a.py" if "You are worker1" in body["messages"][1]["content"] else "b.py"
            return write(name) if len(body["messages"]) == 2 else done(name)

        with patch.object(llm, "is_local", return_value=False):
            report = self.run_team("Create two files", review=[plan(("a", ["a.py"]), ("b", ["b.py"])), APPROVE], coding=[reply])
        self.assertEqual(report["status"], "complete", report)
        self.assertTrue((self.root / "a.py").exists() and (self.root / "b.py").exists())

    def test_ctrl_c_stops_everyone_and_leaves_the_project_alone(self):
        crews = []
        real = team.Crew.code

        def interrupted(crew, task):
            crews.append(crew)
            real(crew, task)
            raise KeyboardInterrupt

        with patch.object(team.Crew, "code", interrupted):
            report = self.run_team("Create a.py", {"workers": 1, "evaluators": 1, "testers": 0}, coding=[write("a.py"), done("a.py")])
        self.assertEqual(report["status"], "stopped")
        self.assertEqual(list(self.root.iterdir()), [])
        with self.assertRaises(PermissionError):
            team.Member("worker1", crews[0]).claim([self.root / "late.py"])

    def test_failed_model_is_reported_for_recovery(self):
        report = self.run_team("Create a.py", coding=[503], review=[plan(("a", []))])
        self.assertIn("busy", report["model_problem"])

    def test_questions_do_not_start_the_team(self):
        self.assertEqual(self.run_team("What is this?", task=["A project."])["coding_summary"], "A project.")
        self.assertEqual(len(self.server.requests), 1)

    def test_single_agent_moves_a_folder_and_keeps_line_ending_changes(self):
        (self.root / "old").mkdir()
        (self.root / "old" / "a.py").write_text("x = 1\n")
        report = self.run_team(
            f"Move {self.root / 'old'} to new", {},
            coding=[("move_file", {"source_path": "old", "destination_path": "new"}), done("new/a.py")],
        )
        self.assertEqual(report["status"], "complete", report)
        self.assertEqual([p.name for p in self.root.iterdir()], ["new"])
        self.assertIn("Move old to new", self.prompts("coding")[0])
        report = self.run_team("Fix new/a.py", {}, coding=[write("new/a.py", "x = 1"), done("new/a.py")])
        self.assertEqual((self.root / "new" / "a.py").read_bytes(), b"x = 1", report)

    def test_too_large_project_is_changed_in_place_and_undone_on_no(self):
        (self.root / "a.py").write_text("x = 0\n")
        with patch.object(team, "MAX_COPY_BYTES", 1):
            with patch.object(agent_utils, "approve_changes", return_value=False):
                report = self.run_team("Fix a.py", {}, coding=[write("a.py"), done("a.py")])
            self.assertEqual(report["status"], "declined")
            self.assertEqual((self.root / "a.py").read_text(), "x = 0\n")
            self.assertEqual(self.run_team("Fix a.py", {}, coding=[write("a.py"), done("a.py")])["status"], "complete")
            with self.assertRaisesRegex(ValueError, "too large"):
                self.run_team("Fix a.py")

    def test_old_leftover_copies_are_removed(self):
        old, new, kept = (self.temp / name for name in ("dex-team-old", "dex-team-new", "dex-kept-old"))
        for folder in (old, new, kept):
            folder.mkdir()
        for folder in (old, kept):
            os.utime(folder, (0, 0))
        team.remove_leftovers()
        self.assertEqual([old.exists(), new.exists(), kept.exists()], [False, True, True])

    def test_failed_copy_back_restores_the_project(self):
        workspace = self.temp / "w"
        workspace.mkdir()
        for name in ("a.py", "b.py"):
            (workspace / name).write_text("new\n")
            (self.root / name).write_text("old\n")
        before = supervisor._project_snapshot()
        real = team.shutil.copyfile

        def fail_second(source, target, **options):
            if Path(target) == self.root / "b.py":
                raise OSError("disk full")
            return real(source, target, **options)

        with patch.object(team.shutil, "copyfile", fail_second), self.assertRaises(OSError):
            team._bring_back(["a.py", "b.py"], workspace, self.root, before)
        self.assertEqual((self.root / "a.py").read_text(), "old\n")


# Only the new tests run here, not the inherited ones.
for _name in [name for name in dir(test_flow.FlowTests) if name.startswith("test_")]:
    setattr(TeamTests, _name, None)

if __name__ == "__main__":
    unittest.main()
