import os
import subprocess
import unittest
from pathlib import Path

import helpers
from dt import config, gitops, proc

TICKET = "TAPLO-1"
BRANCH = "feature/TAPLO-1-close-button"
REPO = "taplo-desktop"


def git(cwd, *args):
    result = subprocess.run(["git"] + list(args), cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise AssertionError(result.stderr.decode())
    return result.stdout.decode().strip()


class GitTestCase(helpers.HomeTestCase):
    """Real Git; github.com is redirected to a bare repository in the temporary folder."""

    def setUp(self):
        super().setUp()
        (self.home / "gitconfig").write_text(
            "[user]\n name = Test\n email = test@example.com\n[init]\n defaultBranch = main\n"
            '[url "file://{}/"]\n insteadOf = https://github.com/\n'.format(self.home / "remote")
        )
        os.environ["GIT_CONFIG_GLOBAL"] = str(self.home / "gitconfig")
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        # Git older than 2.32 does not know GIT_CONFIG_GLOBAL, so HOME points to the same file as well.
        os.environ["HOME"] = str(self.home / "user")
        (self.home / "user").mkdir()
        (self.home / "user" / ".gitconfig").write_text((self.home / "gitconfig").read_text())
        self.project = config.load_project("taplo")
        self.remote = self.home / "remote" / "synterra-software" / (REPO + ".git")
        self.remote.mkdir(parents=True)
        git(self.remote, "init", "-q", "--bare", "-b", "main")
        seed = self.home / "seed"
        git(self.home, "clone", "-q", str(self.remote), str(seed))
        (seed / "src").mkdir()
        (seed / "src" / "a.ts").write_text("a\n")
        (seed / ".gitignore").write_text("node_modules\n")
        (seed / ".env.example").write_text("URL=example\n")
        (seed / ".env.production").write_text("URL=prod\n")
        git(seed, "add", "-Af")
        git(seed, "commit", "-qm", "seed")
        git(seed, "push", "-q", "origin", "main")
        self.seed = seed
        self.main_sha = git(seed, "rev-parse", "HEAD")

    def worktree(self):
        return Path(gitops.ensure_worktree(self.project, TICKET, REPO, BRANCH)["worktree"])

    def remote_sha(self, branch):
        return git(self.remote, "rev-parse", "refs/heads/" + branch)


class WorktreeTest(GitTestCase):
    def test_clone_is_reused_and_updated(self):
        clone = gitops.ensure_clone(self.project, REPO)
        self.assertEqual(clone, config.home() / "taplo" / ".repos" / REPO)
        (self.seed / "new.ts").write_text("x")
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-qm", "next")
        git(self.seed, "push", "-q", "origin", "main")
        gitops.ensure_clone(self.project, REPO)
        self.assertTrue((clone / "new.ts").exists())

    def test_worktree_starts_from_main(self):
        made = gitops.ensure_worktree(self.project, TICKET, REPO, BRANCH)
        path = Path(made["worktree"])
        self.assertEqual(path, config.ticket_dir("taplo", TICKET) / "worktrees" / REPO)
        self.assertEqual(made["base_sha"], self.main_sha)
        self.assertEqual(git(path, "branch", "--show-current"), BRANCH)

    def test_worktree_is_reused(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("changed\n")
        self.assertEqual(self.worktree(), path)
        self.assertEqual((path / "src" / "a.ts").read_text(), "changed\n")

    def move_main(self):
        (self.seed / "new.ts").write_text("x")
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-qm", "next")
        git(self.seed, "push", "-q", "origin", "main")
        return git(self.seed, "rev-parse", "HEAD")

    def test_untouched_worktree_follows_main(self):
        path = self.worktree()
        moved = self.move_main()
        self.assertEqual(gitops.ensure_worktree(self.project, TICKET, REPO, BRANCH)["base_sha"], moved)
        self.assertEqual(gitops.head(path), moved)

    def test_worktree_with_work_stays_on_its_base(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("ours\n")
        self.move_main()
        self.assertEqual(gitops.ensure_worktree(self.project, TICKET, REPO, BRANCH)["base_sha"], self.main_sha)
        sha = gitops.commit(path, "feat: ours")
        self.assertEqual(gitops.ensure_worktree(self.project, TICKET, REPO, BRANCH)["base_sha"], self.main_sha)
        self.assertEqual(gitops.head(path), sha)

    def test_lost_worktree_folder_keeps_commits(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("changed\n")
        sha = gitops.commit(path, "feat: change")
        import shutil
        shutil.rmtree(str(path))
        self.assertEqual(gitops.head(self.worktree()), sha)

    def test_branch_pushed_earlier_is_continued(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("changed\n")
        sha = gitops.commit(path, "feat: change")
        gitops.push(path, BRANCH, "main", TICKET)
        import shutil
        shutil.rmtree(str(config.home() / "taplo"))
        made = gitops.ensure_worktree(self.project, TICKET, REPO, BRANCH)
        self.assertEqual(gitops.head(Path(made["worktree"])), sha)
        self.assertEqual(made["base_sha"], self.main_sha)

    def test_worktree_on_another_branch_is_refused(self):
        path = self.worktree()
        git(path, "checkout", "-qb", "other")
        with self.assertRaises(gitops.GitError):
            self.worktree()

    def test_env_comes_from_example(self):
        self.assertEqual((self.worktree() / ".env").read_text(), "URL=example\n")

    def test_env_prepared_by_the_person_wins(self):
        folder = config.home() / "taplo" / "env"
        folder.mkdir(parents=True)
        (folder / (REPO + ".env")).write_text("URL=localhost\n")
        self.assertEqual((self.worktree() / ".env").read_text(), "URL=localhost\n")

    def test_env_production_is_never_copied(self):
        folder = config.home() / "taplo" / "env"
        folder.mkdir(parents=True)
        (folder / ".env.production").write_text("URL=prod\n")
        self.assertEqual((self.worktree() / ".env").read_text(), "URL=example\n")

    def test_env_is_never_committed(self):
        path = self.worktree()
        self.assertFalse(gitops.dirty(path))
        self.assertNotIn(".env", gitops.changed(path, self.main_sha))

    def test_git_error_is_readable(self):
        with self.assertRaises(gitops.GitError):
            gitops.ensure_clone(self.project, "taplo-missing")


class ChangeTest(GitTestCase):
    def test_changed_sees_shell_edits_and_new_files(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("committed\n")
        gitops.commit(path, "feat: one")
        subprocess.check_call("echo x > 'src/new file.ts'; echo y > src/staged.ts; git add src/staged.ts", shell=True, cwd=str(path))
        self.assertEqual(gitops.changed(path, self.main_sha), ["src/a.ts", "src/new file.ts", "src/staged.ts"])

    def test_fingerprint_changes_with_content(self):
        path = self.worktree()
        self.assertEqual(gitops.fingerprint(path), {":head": self.main_sha})
        (path / "src" / "a.ts").write_text("one\n")
        first = gitops.fingerprint(path)
        (path / "src" / "a.ts").write_text("two\n")
        second = gitops.fingerprint(path)
        self.assertEqual(set(first), {":head", "src/a.ts"})
        self.assertNotEqual(first["src/a.ts"], second["src/a.ts"])

    def test_fingerprint_sees_deleted_renamed_and_executable(self):
        path = self.worktree()
        (path / "src" / "a.ts").rename(path / "src" / "ї.ts")
        (path / ".env.example").chmod(0o755)
        self.assertEqual(set(gitops.fingerprint(path)), {":head", "src/a.ts", "src/ї.ts", ".env.example"})

    def test_fingerprint_is_the_same_when_staged(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("one\n")
        before = gitops.fingerprint(path)
        git(path, "add", "-A")
        self.assertEqual(gitops.fingerprint(path), before)

    def test_commit_takes_everything(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("one\n")
        (path / "src" / "b.ts").write_text("new\n")
        self.assertTrue(gitops.dirty(path))
        sha = gitops.commit(path, "feat: one")
        self.assertFalse(gitops.dirty(path))
        self.assertEqual(gitops.head(path), sha)

    def test_commit_without_changes_returns_head(self):
        self.assertEqual(gitops.commit(self.worktree(), "feat: none"), self.main_sha)


class PushTest(GitTestCase):
    def test_push_publishes_the_ticket_branch(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("one\n")
        sha = gitops.commit(path, "feat: one")
        gitops.push(path, BRANCH, "main", TICKET)
        gitops.push(path, BRANCH, "main", TICKET)
        self.assertEqual(self.remote_sha(BRANCH), sha)

    def test_push_refuses_base_and_foreign_branches(self):
        path = self.worktree()
        for branch in ("main", "master", "develop", "feature/OTHER-1-x", "feature/TAPLO-10-x", "--force", "+" + BRANCH, ":" + BRANCH):
            with self.assertRaises(gitops.GitError):
                gitops.push(path, branch, "main", TICKET)
        self.assertEqual(self.remote_sha("main"), self.main_sha)

    def test_push_refuses_base_named_like_the_ticket(self):
        with self.assertRaises(gitops.GitError):
            gitops.push(self.worktree(), BRANCH, BRANCH, TICKET)

    def test_push_refuses_when_worktree_is_on_another_branch(self):
        path = self.worktree()
        git(path, "checkout", "-qb", "feature/TAPLO-1-other")
        with self.assertRaises(gitops.GitError):
            gitops.push(path, BRANCH, "main", TICKET)

    def test_push_rejected_when_remote_moved(self):
        path = self.worktree()
        (path / "src" / "a.ts").write_text("ours\n")
        gitops.commit(path, "feat: ours")
        gitops.push(path, BRANCH, "main", TICKET)
        git(self.seed, "fetch", "-q")
        git(self.seed, "checkout", "-q", BRANCH)
        (self.seed / "src" / "a.ts").write_text("person\n")
        git(self.seed, "commit", "-qam", "person")
        git(self.seed, "push", "-q", "origin", BRANCH)
        other_sha = git(self.seed, "rev-parse", "HEAD")
        (path / "src" / "a.ts").write_text("ours again\n")
        gitops.commit(path, "feat: ours again")
        with self.assertRaises(gitops.GitError):
            gitops.push(path, BRANCH, "main", TICKET)
        self.assertEqual(self.remote_sha(BRANCH), other_sha)


class ProcTest(helpers.HomeTestCase):
    def test_result(self):
        result = proc.run(["sh", "-c", "echo out; echo err >&2; exit 3"])
        self.assertEqual((result.code, result.out, result.err), (3, "out\n", "err\n"))

    def test_missing_program_is_a_failed_result(self):
        self.assertEqual(proc.run(["no-such-program-xyz"]).code, 127)

    def test_timeout_stops_the_whole_group(self):
        marker = self.home / "late"
        result = proc.run(["sh", "-c", "(sleep 2; touch {}) & sleep 30".format(marker)], timeout=0.5)
        self.assertEqual(result.code, 124)
        import time
        time.sleep(2.2)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
