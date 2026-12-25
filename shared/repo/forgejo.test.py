# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for forgejo.py without a server: python3 shared/repo/forgejo.test.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forgejo

for url in ("ssh://git@git.dev:2222/me/a.b.git", "git@git.dev:me/a.b.git", "https://git.dev/me/a.b", "https://git.dev/me/a.b.git"):
    assert forgejo.parse_remote(url) == ("git.dev", "me/a.b"), url

assert forgejo.parse_remote("") == (None, None)

assert forgejo.matches_text("wcag OR screen", "The Screen reader")
assert forgejo.matches_text('"screen reader"', "a screen reader") and not forgejo.matches_text('"screen reader"', "reader screen")
assert not forgejo.matches_text("a b", "only a")
assert forgejo.split_search("no:milestone crash") == ({"no": "milestone"}, "crash")
assert forgejo.split_search("closed:>=2026-12-01") == ({"closed": "2026-12-01"}, "")


def refused(call):
    try:
        call()
    except forgejo.ForgejoError:
        return True


assert refused(lambda: forgejo.split_search("label:bug crash"))


class Server(forgejo.Forgejo):
    """Answers from a table and records what was sent."""
    def __init__(self, answers):
        super().__init__({"url": "https://git.dev"}, ".", "me/x")
        self.answers, self.sent = answers, []

    def api(self, method, path, payload=None, **query):
        self.sent.append((method, path, payload))
        answer = self.answers[path]
        return answer[query["page"] - 1] if "page" in query else answer


# An option this does not know fails the call instead of being dropped.
result = Server({}).gh(["issue", "close", "1", "--unknown"])
assert result.returncode == 1 and "--unknown" in result.stderr, result
assert Server({}).gh(["gist", "list"]).returncode == 1

# A misspelt label is noticed before the title is written.
issue = {"title": "WIP: a", "assignees": [], "labels": [], "html_url": "u", "pull_request": {"draft": True}}
server = Server({"issues/1": issue, "labels": [[{"name": "bug", "id": 7}], []]})
assert server.gh(["issue", "edit", "1", "--title", "b", "--add-label", "bgu"]).returncode == 1
assert not [call for call in server.sent if call[0] != "GET"], server.sent

# A draft stays one when it is retitled.
server.gh(["pr", "edit", "1", "--title", "b"])
assert ("PATCH", "issues/1", {"title": "WIP: b"}) in server.sent, server.sent

# CI: a run ends in `conclusion`, a pull request's run is found by its number, and a job is timed as a whole.
base = {"workflow_id": "ci.yml", "commit_sha": "c", "created": "t0", "started": "t1", "stopped": "t2", "updated": "t3"}
runs = [{**base, "id": 3, "status": "failure", "prettyref": "#4"}, {**base, "id": 2, "status": "running", "prettyref": "fix"},
        {**base, "id": 1, "status": "success", "prettyref": "main"}]
tasks = [{"run_number": 9, "status": "failure", "name": "build", "run_started_at": "t1", "updated_at": "t2"},
         {"run_number": 8, "status": "success", "name": "old", "run_started_at": "t1", "updated_at": "t2"}]
server = Server({"pulls": [[{"number": 4, "head": {"ref": "fix"}}], []],
                 "actions/runs": [{"workflow_runs": runs}, {"workflow_runs": []}],
                 "actions/runs/3": {"index_in_repo": 9, "html_url": "https://git.dev/run", "status": "failure"},
                 "actions/tasks": [{"workflow_runs": tasks}, {"workflow_runs": []}]})
listed = server.run_list(["--branch", "fix", "--json", "databaseId,status,conclusion"], None)
assert listed == [{"databaseId": 3, "status": "completed", "conclusion": "failure"},
                  {"databaseId": 2, "status": "running", "conclusion": None}], listed
assert [job["name"] for job in server.jobs(3)] == ["build"]
assert "failure    build" in server.gh(["run", "view", "3"]).stdout
rerun = server.gh(["run", "rerun", "3", "--failed"])
assert rerun.returncode == 1 and "https://git.dev/run" in rerun.stderr
print("forgejo.test.py: ok")
