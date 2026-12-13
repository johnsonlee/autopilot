import json
import socket
import subprocess
from unittest import mock

from tests.support import Case

from autopilot.pr import PullRequest
from autopilot.repo import SharedRepository, parse_source
from autopilot.resources import GIB, GREEN, RED, YELLOW, Capacity, ResourceProbe, Snapshot, tcp_rtt
from autopilot.runner import CommandError, Result, Runner
from autopilot.task import (AVOIDED, BLOCKED, CLEAR, HITS, INEFFICIENT, Obstacles, Task, Timeline,
                            check_task_id, new_task_id)


class TaskTest(Case):
    def test_ids(self):
        self.assertEqual(new_task_id("Fix: the Login Bug!", 1_800_000_000), "20270115-080000-fix-the-login-bug")
        self.assertEqual(new_task_id("修复", 1_800_000_000), "20270115-080000-task")
        self.assertEqual(check_task_id("a-1"), "a-1")
        for bad in ("", "A", "-a", "a b", "a/b", "x" * 65):
            with self.assertRaises(ValueError):
                check_task_id(bad)

    def test_create_load_and_duplicates(self):
        task = Task.create(self.home, "Demo", self.clock(), "demo")
        self.assertTrue(task.work_dir.is_dir())
        self.assertEqual(task.journal, task.work_dir / "JOURNAL.md")
        self.assertEqual(task.prompt_path(2), task.dir / "prompts" / "round-2.md")
        self.assertEqual(Task.load(self.home, "demo").data["title"], "Demo")
        self.assertEqual({path.name for path in (self.home.lessons, self.home.retro, self.home.archive)},
                         set(self.home.RESERVED))
        for reserved in self.home.RESERVED:
            with self.assertRaisesRegex(ValueError, "is reserved"):
                Task.create(self.home, "Demo", self.clock(), reserved)
            self.assertFalse((self.home.supervision(reserved) / "task.json").exists())
        with self.assertRaisesRegex(ValueError, "already exists"):
            Task.create(self.home, "Demo", self.clock(), "demo")
        with self.assertRaises(KeyError):
            Task.load(self.home, "nope")
        self.assertTrue(Task.create(self.home, "Auto id", self.clock()).id.endswith("-auto-id"))

    def test_rounds_states_and_close(self):
        task = Task.create(self.home, "Demo", self.clock(), "demo")
        task.observe("quiet", 5)
        self.assertEqual((task.round, task.data["marks"]), (0, []))
        self.assertEqual(task.start_round("", 10), 1)
        self.assertEqual(task.start_round("TICKET-2", 70), 2)
        self.assertEqual([r["label"] for r in task.data["rounds"]], ["R1", "TICKET-2"])
        self.assertEqual(task.data["rounds"][0]["ended"], 70)
        snapshot = {"b": {"revision": "r-b", "entry": "text b"}, "a": {"revision": "r-a", "entry": "text a"}}
        task.apply(2, snapshot)
        snapshot["a"]["revision"] = "changed afterwards"
        self.assertEqual((list(task.applied(2)), task.applied(2)["a"]["revision"], task.applied(1)),
                         (["a", "b"], "r-a", {}))
        task.data["agent"] = "devin"
        self.assertEqual(task.author, "devin (model CLI default, effort CLI default)")
        task.data.update(model="swe-1-6", effort="medium")
        self.assertEqual(task.author, "devin (model swe-1-6, effort medium)")
        self.assertEqual(task.end(500), 500)

    def test_a_round_stays_open_until_its_outcome_is_verified(self):
        task = Task.create(self.home, "Demo", self.clock(), "demo")
        self.assertFalse(task.round_open)
        task.start_round("R1", 10)
        self.assertTrue(task.round_open)
        with self.assertRaisesRegex(ValueError, "outcome must be one of achieved, partial, failed"):
            task.finish_round("probably fine", 20)
        task.finish_round("partial", 20)
        self.assertEqual((task.round_open, task.data["rounds"][0]["outcome"], task.data["rounds"][0]["ended"]),
                         (False, "partial", 20))

    def test_close(self):
        task = Task.create(self.home, "Demo", self.clock(), "demo")
        task.start_round("", 10)
        task.start_round("TICKET-2", 70)
        task.close("achieved", 100)
        task.close("achieved", 120)
        self.assertEqual((task.data["rounds"][1]["ended"], task.end(500)), (100, 120))
        empty = Task.create(self.home, "Empty", self.clock(), "empty")
        empty.close("failed", 1)
        self.assertEqual(empty.data["status"], "closed")

    def test_timeline_carves_out_quiet_time_and_resumes_the_semantic_phase(self):
        timeline = Timeline([])
        timeline.mark("working", 0, 1)
        timeline.mark("implement", 10, 1)
        timeline.mark("implement", 12, 1)
        timeline.observe("quiet", 30, 1)
        timeline.observe("active", 40, 1)
        timeline.observe("unknown", 41, 1)
        timeline.observe("quiet", 35, 1)
        timeline.observe("active", 60, 1)
        timeline.observe("exited", 100, 1)
        timeline.observe("active", 110, 2)
        self.assertEqual([m["phase"] for m in timeline.marks],
                         ["working", "implement", "quiet", "implement", "quiet", "implement", "quiet", "working"])
        self.assertEqual(timeline.marks[4]["at"], 40)
        self.assertEqual(timeline.durations(130), {
            1: {"working": 10, "implement": 60, "quiet": 40}, 2: {"working": 20}})
        self.assertEqual(Timeline([]).durations(5), {})

    def test_obstacles_matrix_and_validation(self):
        obstacles = Obstacles([])
        with self.assertRaisesRegex(ValueError, "status must be"):
            obstacles.sight("k", "bad", 1, 0, title="t")
        with self.assertRaisesRegex(ValueError, "scope must be"):
            obstacles.sight("k", BLOCKED, 1, 0, title="t", scope="bad")
        with self.assertRaisesRegex(ValueError, "needs a title"):
            obstacles.sight("k", BLOCKED, 1, 0)
        with self.assertRaises(KeyError):
            obstacles.resolve("k", 1)
        obstacles.sight("slow-ci", INEFFICIENT, 1, 10, title="Slow CI", cost=60)
        obstacles.sight("slow-ci", BLOCKED, 1, 20, scope="common", cause="queue", cost=30)
        obstacles.sight("slow-ci", AVOIDED, 2, 90)
        obstacles.sight("flaky", AVOIDED, 1, 5, title="Flaky test")
        item = obstacles.get("slow-ci")
        self.assertEqual((item["scope"], item["cause"], item["title"]), ("common", "queue", "Slow CI"))
        self.assertEqual([cells for _, cells in obstacles.matrix([1, 2, 3])],
                         [[BLOCKED, AVOIDED, CLEAR], [AVOIDED, CLEAR, CLEAR]])
        self.assertEqual((obstacles.count(1, HITS), obstacles.count(2, HITS)), (1, 0))
        self.assertEqual(obstacles.cost(), 90)
        self.assertIsNone(obstacles.get("nope"))

    def test_open_obstacles_over_time(self):
        obstacles = Obstacles([])
        self.assertEqual(obstacles.open_over_time(0, 100), [(0, 0), (100, 0)])
        obstacles.sight("a", BLOCKED, 1, 10, title="A")
        obstacles.sight("b", INEFFICIENT, 1, 20, title="B")
        obstacles.sight("c", AVOIDED, 1, 25, title="C")
        obstacles.resolve("a", 40)
        self.assertEqual(obstacles.open_over_time(0, 100), [(0, 0), (10, 1), (20, 2), (40, 1), (100, 1)])
        obstacles.sight("a", BLOCKED, 1, 50)
        self.assertIsNone(obstacles.get("a")["resolved_at"])
        self.assertEqual(obstacles.open_over_time(0, 100),
                         [(0, 0), (10, 1), (20, 2), (40, 1), (50, 2), (100, 2)])
        self.assertEqual(obstacles.open_over_time(0, 15)[-1], (50, 2))


def shot(**changes):
    values = dict(cpus=16, load1=2.0, load5=2.0, load15=2.0, memory_total=64 * GIB,
                  memory_available=32 * GIB, disk_free=100 * GIB, rx_bps=0.0, tx_bps=0.0,
                  rtt_ms=None, network_probed=False, sessions=(), top=())
    values.update(changes)
    return Snapshot(**values)


class ResourcesTest(Case):
    def test_capacity_levels(self):
        green = Capacity.of(shot())
        self.assertEqual((green.level, green.slots, green.stall_factor, green.reasons), (GREEN, 7, 1, ()))
        self.assertEqual(Capacity.of(shot(memory_available=14 * GIB)).slots, 0)
        yellow = Capacity.of(shot(load1=15.0, network_probed=True, rtt_ms=900.0))
        self.assertEqual((yellow.level, yellow.stall_factor, yellow.interval), (YELLOW, 2, 10.0))
        self.assertEqual(yellow.reasons, ("load 15.0 on 16 cores", "network latency 900 ms"))
        red = Capacity.of(shot(load1=40.0, memory_available=10 * GIB, disk_free=GIB,
                               network_probed=True, rtt_ms=None))
        self.assertEqual((red.level, red.stall_factor), (RED, 4))
        self.assertEqual(red.reasons, ("load 40.0 on 16 cores", "1.0 GiB disk free", "network unreachable",
                                       "16% memory available"))
        self.assertEqual(Capacity.of(shot(network_probed=True, rtt_ms=20.0)).level, GREEN)
        self.assertEqual(Capacity.of(shot(memory_total=0)).level, GREEN)
        self.assertEqual(red.to_dict()["level"], RED)
        self.assertIn("load1", shot().to_dict())

    def test_admission(self):
        self.assertTrue(Capacity.of(shot()).admits(3))
        strained = Capacity.of(shot(load1=15.0))
        self.assertTrue(strained.admits(0))
        self.assertFalse(strained.admits(1))
        self.assertFalse(Capacity.of(shot(load1=40.0)).admits(0))

    def test_macos_probe(self):
        self.machine(load=3.0, free_pages=1000)
        counters = iter(["en0 1500 <Link#4> aa:bb 10 0 1000 10 0 2000 0\nlo0 16384 <Link#1> 5 0 999999 5 0 999999 0\n"
                         "en0 1500 10.0.0 host 10 - 1000 10 - 2000 -\n",
                         "en0 1500 <Link#4> aa:bb 10 0 2000 10 0 2500 0\n"])
        self.runner.on(["netstat"], lambda argv, _: Result(0, next(counters)))
        self.runner.on(["ps"], Result(0, "%CPU %MEM COMM\n 1.0 2.0 /bin/a\n 9.5 1.0 /opt/b c\nbad line\n"))
        self.runner.on(["tmux", "list-sessions"], Result(0, "autopilot-x\nother\n"))
        probe = ResourceProbe(self.runner, system="Darwin", sleep=self.clock.sleep)
        snapshot = probe.snapshot(str(self.root), sample=2.0, host="example.com")
        self.assertEqual((snapshot.cpus, snapshot.load1, snapshot.memory_total), (16, 3.0, 64 * GIB))
        self.assertEqual(snapshot.memory_available, 1000 * 16384)
        self.assertEqual((snapshot.rx_bps, snapshot.tx_bps), (4000.0, 2000.0))
        self.assertEqual((snapshot.rtt_ms, snapshot.network_probed), (20.0, True))
        self.assertEqual(snapshot.sessions, ("autopilot-x",))
        self.assertEqual(snapshot.top[0], ("b c", 9.5, 1.0))
        self.assertGreater(snapshot.disk_free, 0)

    def test_macos_probe_without_page_size_or_sampling(self):
        self.machine()
        self.runner.on(["sysctl"], Result(1))
        self.runner.on(["vm_stat"], Result(0, "Pages free: 10.\n"))
        probe = ResourceProbe(self.runner, system="Darwin", sleep=self.clock.sleep, cpu_count=lambda: None)
        snapshot = probe.snapshot(str(self.root), sample=0)
        self.assertEqual((snapshot.cpus, snapshot.memory_total, snapshot.memory_available), (1, 0, 40960))
        self.assertEqual((snapshot.rx_bps, snapshot.rtt_ms, snapshot.network_probed), (0.0, None, False))

    def test_linux_probe(self):
        files = {"/proc/meminfo": "MemTotal: 8000000 kB\nMemFree: 100 kB\nMemAvailable: 4000000 kB\n",
                 "/proc/net/dev": "Inter-| Receive\n face |bytes\n    lo: 9 0 0 0 0 0 0 0 9 0 0 0 0 0 0 0\n"
                                  "  eth0: 500 0 0 0 0 0 0 0 700 0 0 0 0 0 0 0\n"}
        probe = ResourceProbe(self.runner, system="Linux", sleep=self.clock.sleep, read=files.__getitem__,
                              loadavg=lambda: (1.0, 1.0, 1.0), cpu_count=lambda: 4, disk_free=lambda path: 5)
        snapshot = probe.snapshot("/", sample=1.0)
        self.assertEqual((snapshot.memory_total, snapshot.memory_available), (8000000 * 1024, 4000000 * 1024))
        self.assertEqual((snapshot.rx_bps, snapshot.disk_free), (0.0, 5))
        files["/proc/meminfo"] = "MemTotal: 10 kB\nMemFree: 4 kB\n"
        self.assertEqual(probe.snapshot("/", sample=0).memory_available, 4096)

    def test_tcp_rtt(self):
        with mock.patch("socket.create_connection") as connect:
            self.assertGreaterEqual(tcp_rtt("example.com"), 0.0)
            connect.side_effect = socket.timeout()
            self.assertIsNone(tcp_rtt("example.com"))


def view(**changes):
    data = {"number": 7, "url": "https://github.com/o/r/pull/7", "title": "T", "state": "OPEN",
            "isDraft": False, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "reviewDecision": "", "statusCheckRollup": [{"conclusion": "SUCCESS"}]}
    data.update(changes)
    return data


class PullRequestTest(Case):
    def gh(self, pr_view, unresolved=0):
        threads = {"data": {"repository": {"pullRequest": {"reviewThreads": {
            "nodes": [{"isResolved": False}] * unresolved + [{"isResolved": True}],
            "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps(pr_view)))
        self.runner.on(["gh", "api", "graphql"], Result(0, json.dumps(threads)))
        return PullRequest(self.runner, "7", "o/r")

    def test_clean_pull_request(self):
        status = self.gh(view()).status()
        self.assertEqual((status.verdict, status.clean, status.merged, status.blockers), ("clean", True, False, ()))
        self.assertIn("--repo", self.runner.argvs("gh", "pr", "view")[0])
        self.assertIn("number=7", self.runner.argvs("gh", "api")[0])
        self.assertEqual(status.to_dict()["checks"], {"passing": 1, "failing": 0, "pending": 0})

    def test_every_blocker_is_named(self):
        status = self.gh(view(isDraft=True, mergeable="CONFLICTING", mergeStateStatus="DIRTY",
                              reviewDecision="CHANGES_REQUESTED",
                              statusCheckRollup=[{"conclusion": "FAILURE"}, {"status": "IN_PROGRESS", "conclusion": ""},
                                                 {"state": "PENDING"}, {"state": "SUCCESS"}, {}]), unresolved=2).status()
        self.assertEqual(status.blockers, (
            "is a draft", "has merge conflicts", "2 failing check(s)", "2 pending check(s)",
            "2 unresolved review thread(s)", "changes requested by a reviewer"))
        self.assertEqual(status.verdict, "not-clean")
        behind = self.gh(view(mergeStateStatus="BEHIND", statusCheckRollup=None)).status()
        self.assertEqual(behind.blockers, ("not up to date with its base branch",))

    def pages(self, *pages):
        queue = [Result(0, json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": {
            "nodes": [{"isResolved": resolved}] * count,
            "pageInfo": {"hasNextPage": more, "endCursor": "cursor-%d" % index}}}}}}))
            for index, (count, resolved, more) in enumerate(pages, start=1)]
        self.runner.on(["gh", "api", "graphql"], lambda argv, _: queue.pop(0) if len(queue) > 1 else queue[0])

    def test_every_page_of_review_threads_is_inspected(self):
        request = self.gh(view())
        self.pages((100, True, True), (100, True, True), (1, False, False))
        status = request.status()
        self.assertEqual((status.unresolved, status.verdict), (1, "not-clean"))
        calls = self.runner.argvs("gh", "api")
        self.assertEqual(len(calls), 3)
        self.assertNotIn("cursor=cursor-1", calls[0])
        self.assertEqual(calls[2][-1], "cursor=cursor-2")

    def test_an_endless_thread_listing_is_never_called_clean(self):
        request = self.gh(view())
        self.pages((100, True, True))
        with self.assertRaisesRegex(RuntimeError, "could not inspect every review thread"):
            request.status()

    def test_merged_closed_and_non_github_urls(self):
        self.assertEqual(self.gh(view(state="MERGED", mergeStateStatus="DIRTY")).status().verdict, "merged")
        self.assertEqual(self.gh(view(state="CLOSED")).status().verdict, "closed")
        self.runner.calls.clear()
        local = PullRequest(self.runner, "7")
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps(view(url="https://git.example/x/7"))))
        self.assertEqual(local.status().unresolved, 0)
        self.assertEqual(self.runner.argvs("gh", "api"), [])
        self.assertNotIn("--repo", self.runner.argvs("gh", "pr", "view")[0])

    def watch(self, views, **options):
        queue = [Result(0, json.dumps(item)) for item in views]
        request = self.gh(view())
        self.runner.on(["gh", "pr", "view"], lambda argv, _: queue.pop(0) if len(queue) > 1 else queue[0])
        settings = dict(timeout=100, interval=30)
        settings.update(options)
        return request.watch(self.clock, self.clock.sleep, **settings)

    def test_watch(self):
        self.assertEqual(self.watch([view(), view(), view(state="MERGED")])[0], "merged")
        self.assertEqual(self.watch([view(state="CLOSED")])[0], "closed")
        event, status = self.watch([view(), view(mergeStateStatus="BEHIND")])
        self.assertEqual((event, status.verdict), ("changed", "not-clean"))
        self.assertEqual(self.watch([view()])[0], "timeout")


class RepositoryTest(Case):
    def test_sources(self):
        self.assertEqual(parse_source("octo/repo"), ("octo", "repo", "https://github.com/octo/repo.git"))
        self.assertEqual(parse_source("https://github.com/octo/repo.git")[:2], ("octo", "repo"))
        self.assertEqual(parse_source("git@github.com:octo/repo.git")[:2], ("octo", "repo"))
        self.assertEqual(parse_source("ssh://git@host/octo/repo/")[:2], ("octo", "repo"))
        local = self.root / "bare.git"
        local.mkdir()
        self.assertEqual(parse_source(str(local)), ("local", "bare", str(local)))
        self.assertEqual(parse_source(str(self.root / "plain"))[:2], ("local", "plain"))

    def test_shared_clone_and_task_worktrees_with_real_git(self):
        git = Runner()
        upstream = self.root / "upstream"
        upstream.mkdir()
        for args in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit",
                                                     "-q", "--allow-empty", "-m", "init"]):
            git.run(["git", "-C", str(upstream)] + args, check=True)
        repository = SharedRepository(self.home, git, str(upstream))
        self.assertEqual(repository.slug, "local/upstream")
        clone = repository.sync()
        self.assertEqual(clone, self.home.repository("local", "upstream"))
        self.assertEqual(repository.sync(), clone)
        self.assertEqual(repository.default_base(), "origin/main")
        tree = repository.worktree("t1", "autopilot/t1")
        self.assertTrue((tree / ".git").exists())
        self.assertEqual(repository.worktree("t1", "autopilot/t1"), tree)
        self.assertEqual(repository.worktree("t2", "autopilot/t1-b", "HEAD"), self.home.worktree("t2", "upstream"))
        repository.remove_worktree("t1")
        repository.remove_worktree("t1")
        self.assertFalse(tree.exists())
        self.assertEqual(repository.worktree("t1", "autopilot/t1"), tree)
        git.run(["git", "-C", str(clone), "remote", "set-head", "origin", "-d"], check=True)
        self.assertEqual(repository.default_base(), "HEAD")
        with self.assertRaises(CommandError):
            SharedRepository(self.home, git, str(self.root / "missing")).sync()
