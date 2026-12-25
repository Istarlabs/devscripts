# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""The part of the `gh` command line repo.py uses, answered by a Forgejo server.

repo.py hands every `gh ...` call to `Forgejo.gh` when the repository's origin is a host named in
~/.config/devscripts/forgejo.toml, and gets back what gh would have given it: the same --json field
names, an exit code, an error on stderr. So a command is written once, against gh, and works on both.
A gh option this does not know is an error, never ignored.

    ["git.dev"]                       # the host in the origin remote
    url = "https://git.dev"
    wallet_key = "forgejo_token"      # KDE Wallet entry with the API token; $FORGEJO_TOKEN wins

The token needs the scopes write:repository, write:issue and write:user (the last one to create repositories).

What Forgejo has no counterpart for:
- a close reason: `not planned` is not recorded, and said so;
- starting a CI run again and reading its log through the API: refused, with the link to the run;
- timings per step: per job instead.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".config" / "devscripts" / "forgejo.toml"
PAGE = 50
DRAFT_PREFIX = "WIP: "
FINISHED = {"success", "failure", "cancelled", "skipped"}

# What GitHub puts into every new repository and Forgejo does not; repo.py's `labels` adds them there.
GITHUB_LABELS = [
    {"name": "bug", "color": "d73a4a", "description": "Something isn't working"},
    {"name": "documentation", "color": "0075ca", "description": "Improvements or additions to documentation"},
    {"name": "duplicate", "color": "cfd3d7", "description": "This issue or pull request already exists"},
    {"name": "enhancement", "color": "a2eeef", "description": "New feature or request"},
    {"name": "good first issue", "color": "7057ff", "description": "Good for newcomers"},
    {"name": "help wanted", "color": "008672", "description": "Extra attention is needed"},
    {"name": "invalid", "color": "e4e669", "description": "This doesn't seem right"},
    {"name": "question", "color": "d876e3", "description": "Further information is requested"},
    {"name": "wontfix", "color": "ffffff", "description": "This will not be worked on"},
]


class ForgejoError(Exception):
    """Reported the way gh reports one: a line on stderr and a non-zero exit code."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ForgejoError(f"not supported on Forgejo: gh {self.prog}: {message}")


def parse_remote(url):
    """(host, owner/name) of a remote url: ssh://git@host:port/o/r.git, git@host:o/r.git or https://host/o/r."""
    match = (re.fullmatch(r"\w+://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+?)(?:\.git)?/?", url)
             or re.fullmatch(r"(?:[^@/]+@)?([^/:]+):(.+?)(?:\.git)?/?", url))

    return match.groups() if match else (None, None)


def configured():
    return tomllib.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.is_file() else {}


def for_checkout(root):
    """The server behind the origin of this checkout, or None when it is not a configured Forgejo."""
    hosts = configured()

    if not hosts:
        return None

    origin = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True)
    host, repository = parse_remote(origin.stdout.strip())

    return Forgejo(hosts[host], root, repository) if host in hosts else None


def for_host(name, root):
    """The server to create a repository on: the one named, or the only one configured."""
    hosts = configured()

    if not name and len(hosts) == 1:
        name = next(iter(hosts))

    if name not in hosts:
        raise ForgejoError(f"name one of the hosts in {CONFIG}: {', '.join(hosts) or '(none configured)'}")

    return Forgejo(hosts[name], root, None)


def matches_text(query, text):
    """GitHub's search as far as it is used here: words are ANDed, OR separates groups, "..." is a phrase."""
    text = text.lower()
    groups = [[]]

    for phrase, word in re.findall(r'"([^"]*)"|(\S+)', query):
        if word == "OR":
            groups.append([])
        elif word != "AND":
            groups[-1].append((phrase or word).lower())

    return any(group and all(term in text for term in group) for group in groups)


def split_search(query):
    """The qualifiers repo.py passes, taken out of a --search text. Any other one is refused, not searched for."""
    qualifiers = {}

    def take(match):
        qualifiers[match[1]] = match[2]
        return ""

    text = re.sub(r"(?<!\S)(closed|merged):>=(\S+)", take, query)
    text = re.sub(r"(?<!\S)(no):(milestone)(?!\S)", take, text).strip()
    unknown = re.search(r'(?<!\S)-?(is|in|label|author|assignee|state|milestone|no|created|updated|closed|merged|sort):\S+',
                        re.sub(r'"[^"]*"', "", text))

    if unknown:
        raise ForgejoError(f"the search qualifier {unknown[0]} is not supported on Forgejo")

    return qualifiers, text


def names(items):
    return [{"name": item["name"]} for item in items or []]


def people(items):
    return [{"login": item["login"]} for item in items or []]


def issue_fields(item):
    return {"number": item["number"], "title": item["title"], "body": item["body"], "state": item["state"].upper(),
            "url": item["html_url"], "labels": names(item["labels"]), "assignees": people(item["assignees"]),
            "createdAt": item["created_at"], "updatedAt": item["updated_at"], "closedAt": item["closed_at"]}


def pull_fields(item):
    state = "MERGED" if item["merged"] else item["state"].upper()

    # Forgejo answers false for a draft and a closed one too, which is no conflict.
    verdict = (("MERGEABLE", "CLEAN") if item["mergeable"] else ("DRAFT", "DRAFT") if item["draft"]
               else (state, state) if state != "OPEN" else ("CONFLICTING", "DIRTY"))

    return {**issue_fields(item), "state": state,
            "isDraft": item["draft"], "mergedAt": item["merged_at"],
            "baseRefName": item["base"]["ref"], # The ref of a deleted branch is refs/pull/N/head; the label keeps its name.
            "headRefName": item["head"]["label"] or item["head"]["ref"],
            "mergeable": verdict[0], "mergeStateStatus": verdict[1]}


def run_fields(item):
    """A run in gh's terms, where `status` says whether it is over and `conclusion` how it ended."""
    done = item["status"] in FINISHED

    return {"databaseId": item["id"], "name": item["workflow_id"], "headSha": item["commit_sha"],
            "status": "completed" if done else item["status"], "conclusion": item["status"] if done else None,
            "createdAt": item["created"], "startedAt": item["started"] if done else item["created"],
            "updatedAt": item["stopped"] if done else item["updated"]}


class Forgejo:
    def __init__(self, server, root, repository):
        self.url = server["url"].rstrip("/")
        self.wallet_key = server.get("wallet_key", "forgejo_token")
        self.root = root
        self.repository = repository
        self._token = None
        self._login = None

    # --- transport ---------------------------------------------------------------------------

    def token(self):
        if self._token is None:
            self._token = os.environ.get("FORGEJO_TOKEN", "").strip()

        if not self._token:
            read = subprocess.run(["kwallet-query", "-r", self.wallet_key, "kdewallet"], capture_output=True, text=True)
            self._token = read.stdout.strip() if read.returncode == 0 else ""

        if not self._token or " " in self._token:
            self._token = None
            raise ForgejoError(f"no Forgejo token: set FORGEJO_TOKEN or the KDE Wallet entry {self.wallet_key}")

        return self._token

    def api(self, method, path, payload=None, **query):
        """One request; `path` is below the repository unless it starts with a slash."""
        if not path.startswith("/"):
            path = f"/repos/{self.repository}/{path}".rstrip("/")

        address = f"{self.url}/api/v1{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        request = urllib.request.Request(
            address, method=method, data=None if payload is None else json.dumps(payload).encode(),
            headers={"Authorization": f"token {self.token()}", "Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                body = answer.read()
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")

            try:
                text = json.loads(text).get("message") or text
            except (json.JSONDecodeError, AttributeError):
                pass

            raise ForgejoError(f"{method} {path}: HTTP {error.code}: {text.strip()[:400]}") from error
        except OSError as error:
            raise ForgejoError(f"{self.url} does not answer: {error}") from error

        return json.loads(body) if body else None

    def pages(self, path, keep=lambda item: True, limit=None, **query):
        """Every item `keep` accepts, up to `limit` of them. Filtered here, so a limit counts matches."""
        found, page = [], 1

        while limit is None or len(found) < limit:
            items = self.api("GET", path, page=page, limit=PAGE, **query) or []
            found += [item for item in items if keep(item)]
            page += 1

            # The server may allow fewer per page than asked for, so only an empty page is the end.
            if not items:
                break

        return found[:limit]

    def me(self):
        self._login = self._login or self.api("GET", "/user")["login"]
        return self._login

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.root, capture_output=True, text=True)

    # --- the gh command line -----------------------------------------------------------------

    def gh(self, arguments, text=None, capture=True):
        """Run `gh <arguments>` against this server; the result reads like subprocess.run's."""
        try:
            handler = getattr(self, f"{arguments[0]}_{arguments[1]}".replace("-", "_"), None) \
                if arguments[0] != "api" else self.raw_api

            if handler is None:
                raise ForgejoError(f"not supported on Forgejo: gh {' '.join(arguments[:2])}")

            rest = arguments[1:] if arguments[0] == "api" else arguments[2:]
            answer = handler(rest, text)
            output = answer if isinstance(answer, str) else "" if answer is None else json.dumps(answer)
            result = subprocess.CompletedProcess(arguments, 0, output + "\n" if output else "", "")
        except ForgejoError as error:
            result = subprocess.CompletedProcess(arguments, 1, "", f"{error}\n")

        if not capture:
            sys.stdout.write(result.stdout)
            sys.stdout.flush()
            sys.stderr.write(result.stderr)

        return result

    @staticmethod
    def select(items, wanted):
        """Only the --json fields asked for; one this module does not provide is a KeyError worth seeing."""
        fields = wanted.split(",")

        if isinstance(items, dict):
            return {field: items[field] for field in fields}

        return [{field: item[field] for field in fields} for item in items]

    def raw_api(self, arguments, text):
        """`gh api` for the endpoints both servers have under the same path: milestones and comments."""
        parser = Parser(prog="api")
        parser.add_argument("endpoint")
        parser.add_argument("--method", default="GET")
        parser.add_argument("--input")
        parser.add_argument("--jq")
        options = parser.parse_args(arguments)
        path, _, query = options.endpoint.removeprefix("repos/{owner}/{repo}/").partition("?")

        if jobs := re.fullmatch(r"actions/runs/(\d+)/jobs", path):
            return self.jobs(int(jobs[1]))

        if not re.fullmatch(r"milestones(/\d+)?|issues/comments/\d+", path):
            raise ForgejoError(f"not supported on Forgejo: gh api {options.endpoint}")

        if path == "milestones" and options.method == "GET":
            state = urllib.parse.parse_qs(query).get("state", ["open"])[0]
            return [self.numbered(item) for item in self.pages(path, state=state)]

        answer = self.api(options.method, path, json.loads(text) if options.input else None)

        return self.numbered(answer) if path.startswith("milestones") else answer

    @staticmethod
    def numbered(milestone):
        # Forgejo addresses a milestone by its id and has no number per repository.
        return {**milestone, "number": milestone["id"]}

    # --- issues ------------------------------------------------------------------------------

    def label_ids(self, labels):
        known = {item["name"]: item["id"] for item in self.pages("labels")}
        wanted = [name.strip() for entry in labels for name in entry.split(",") if name.strip()]

        if missing := [name for name in wanted if name not in known]:
            raise ForgejoError(f"no such label: {', '.join(missing)}")

        return [known[name] for name in wanted]

    def milestone_id(self, title):
        for item in self.pages("milestones", state="all"):
            if item["title"] == title:
                return item["id"]

        raise ForgejoError(f"no milestone titled {title!r}")

    def login(self, name):
        return self.me() if name == "@me" else name

    def list_items(self, kind, options, keep=lambda item: True, **query):
        """Shared by `issue list` and `pr list`: the search is applied here, Forgejo's knows no OR."""
        qualifiers, text = split_search(options.search or "")

        def wanted(item):
            stamp = item.get("merged_at" if "merged" in qualifiers else "closed_at") or ""
            since = qualifiers.get("merged") or qualifiers.get("closed")

            return (keep(item)
                    and (not since or stamp[:10] >= since)
                    and ("no" not in qualifiers or not item["milestone"])
                    and (not text or matches_text(text, f"{item['title']}\n{item['body']}")))

        return self.pages(kind, wanted, options.limit, **query)

    def issue_list(self, arguments, _text):
        parser = Parser(prog="issue list")
        parser.add_argument("--state", default="open")
        parser.add_argument("--limit", type=int, default=30)
        parser.add_argument("--label", action="append", default=[])
        parser.add_argument("--milestone")
        parser.add_argument("--search")
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)
        labels = {name for entry in options.label for name in entry.split(",")}

        def keep(item):
            return (labels <= {label["name"] for label in item["labels"] or []}
                    and (not options.milestone or (item["milestone"] or {}).get("title") == options.milestone))

        items = self.list_items("issues", options, keep, state=options.state, type="issues")

        return self.select([issue_fields(item) for item in items], options.json)

    def issue_view(self, arguments, _text):
        parser = Parser(prog="issue view")
        parser.add_argument("number", type=int)
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)
        issue = issue_fields(self.api("GET", f"issues/{options.number}"))

        if "comments" in options.json.split(","):
            # Not paged: this endpoint returns all of them at once.
            issue["comments"] = [{"author": {"login": item["user"]["login"]}, "createdAt": item["created_at"],
                                  "body": item["body"]}
                                 for item in self.api("GET", f"issues/{options.number}/comments")]

        return self.select(issue, options.json)

    def issue_create(self, arguments, text):
        parser = Parser(prog="issue create")
        parser.add_argument("--title", required=True)
        parser.add_argument("--body-file", required=True, choices=["-"])
        parser.add_argument("--assignee", action="append", default=[])
        parser.add_argument("--label", action="append", default=[])
        parser.add_argument("--milestone")
        options = parser.parse_args(arguments)
        payload = {"title": options.title, "body": text, "assignees": [self.login(name) for name in options.assignee],
                   "labels": self.label_ids(options.label) if options.label else []}

        if options.milestone:
            payload["milestone"] = self.milestone_id(options.milestone)

        return self.api("POST", "issues", payload)["html_url"]

    def edit(self, kind, arguments, text):
        """An issue and a pull request share a number and these fields; only the base is the pull request's own."""
        parser = Parser(prog=f"{kind} edit")
        parser.add_argument("number", type=int)
        parser.add_argument("--title")
        parser.add_argument("--body-file", choices=["-"])
        parser.add_argument("--milestone")
        parser.add_argument("--remove-milestone", action="store_true")
        parser.add_argument("--add-label", action="append", default=[])
        parser.add_argument("--remove-label", action="append", default=[])
        parser.add_argument("--add-assignee", action="append", default=[])

        if kind == "pr":
            parser.add_argument("--base")

        options = parser.parse_args(arguments)
        path = f"issues/{options.number}"
        current = self.api("GET", path)
        payload = {}

        # Every name is looked up before anything is written, so a typo changes nothing.
        added = self.label_ids(options.add_label) if options.add_label else []
        removed = self.label_ids(options.remove_label) if options.remove_label else []

        if options.title:
            # Being a draft is a prefix of the title here; a new title does not end it.
            draft = (current.get("pull_request") or {}).get("draft")
            payload["title"] = options.title if not draft or options.title.startswith(DRAFT_PREFIX) \
                else DRAFT_PREFIX + options.title

        if options.body_file:
            payload["body"] = text

        if options.remove_milestone:
            payload["milestone"] = 0
        elif options.milestone:
            payload["milestone"] = self.milestone_id(options.milestone)

        if options.add_assignee:
            payload["assignees"] = sorted({person["login"] for person in current["assignees"] or []}
                                          | {self.login(name) for name in options.add_assignee})

        if payload:
            self.api("PATCH", path, payload)

        if kind == "pr" and options.base:
            self.api("PATCH", f"pulls/{options.number}", {"base": options.base})

        if added:
            self.api("POST", f"{path}/labels", {"labels": added})

        for label in removed:
            if label in [item["id"] for item in current["labels"] or []]:
                self.api("DELETE", f"{path}/labels/{label}")

        return current["html_url"]

    def issue_edit(self, arguments, text):
        return self.edit("issue", arguments, text)

    def issue_comment(self, arguments, text):
        parser = Parser(prog="issue comment")
        parser.add_argument("number", type=int)
        parser.add_argument("--body-file", required=True, choices=["-"])
        options = parser.parse_args(arguments)

        return self.api("POST", f"issues/{options.number}/comments", {"body": text})["html_url"]

    def issue_close(self, arguments, _text):
        parser = Parser(prog="issue close")
        parser.add_argument("number", type=int)
        parser.add_argument("--reason", default="completed")
        options = parser.parse_args(arguments)
        issue = self.api("PATCH", f"issues/{options.number}", {"state": "closed"})
        note = "" if options.reason == "completed" else f" (Forgejo records no reason: '{options.reason}' is not kept)"

        return f"closed #{options.number} {issue['title']}{note}"

    # --- labels and the repository -----------------------------------------------------------

    def label_list(self, arguments, _text):
        parser = Parser(prog="label list")
        parser.add_argument("--limit", type=int, default=30)
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)

        return self.select(self.pages("labels", limit=options.limit), options.json)

    def label_create(self, arguments, _text):
        parser = Parser(prog="label create")
        parser.add_argument("name")
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--color")
        parser.add_argument("--description")
        options = parser.parse_args(arguments)
        payload = {"name": options.name}

        if options.color:
            payload["color"] = f"#{options.color.lstrip('#')}"

        if options.description:
            payload["description"] = options.description

        existing = next((item for item in self.pages("labels") if item["name"] == options.name), None)

        if existing and not options.force:
            raise ForgejoError(f"label {options.name!r} already exists")

        if existing:
            self.api("PATCH", f"labels/{existing['id']}", payload)
        else:
            self.api("POST", "labels", {"color": "#ededed", **payload})

        return f"label {options.name!r} {'updated' if existing else 'created'}"

    def repo_create(self, arguments, _text):
        parser = Parser(prog="repo create")
        parser.add_argument("name")
        parser.add_argument("--public", action="store_true")
        parser.add_argument("--private", action="store_true")
        parser.add_argument("--source", choices=["."])
        parser.add_argument("--remote", default="origin")
        parser.add_argument("--description", default="")
        options = parser.parse_args(arguments)
        owner, _, name = options.name.rpartition("/")
        payload = {"name": name, "private": not options.public, "description": options.description}

        # The branch the checkout is on, or the server would call its own default the main one.
        if branch := self.git("symbolic-ref", "--short", "HEAD").stdout.strip():
            payload["default_branch"] = branch

        path = "/user/repos" if not owner or owner == self.me() else f"/orgs/{owner}/repos"
        created = self.api("POST", path, payload)
        self.repository = created["full_name"]

        if options.source:
            added = self.git("remote", "add", options.remote, created["ssh_url"])

            if added.returncode != 0:
                raise ForgejoError(f"{created['html_url']} exists now, but the remote does not: {added.stderr.strip()}")

        return created["html_url"]

    def named(self, repository):
        """This server with another repository, for the commands that take --repo."""
        if not repository:
            return self

        other = Forgejo({"url": self.url, "wallet_key": self.wallet_key}, self.root, repository)
        other._token = self._token

        return other

    def repo_edit(self, arguments, _text):
        parser = Parser(prog="repo edit")
        parser.add_argument("repository", nargs="?")
        parser.add_argument("--add-topic", action="append", default=[])
        parser.add_argument("--remove-topic", action="append", default=[])
        parser.add_argument("--visibility", choices=["public", "private"])
        parser.add_argument("--accept-visibility-change-consequences", action="store_true")
        options = parser.parse_args(arguments)
        target = self.named(options.repository)

        for topic in options.add_topic:
            target.api("PUT", f"topics/{urllib.parse.quote(topic, safe='')}")

        for topic in options.remove_topic:
            target.api("DELETE", f"topics/{urllib.parse.quote(topic, safe='')}")

        if options.visibility:
            target.api("PATCH", "", {"private": options.visibility == "private"})

    def repo_view(self, arguments, _text):
        parser = Parser(prog="repo view")
        parser.add_argument("repository", nargs="?")
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)
        target = self.named(options.repository)
        view = target.api("GET", "")

        return self.select({"nameWithOwner": view["full_name"], "visibility": "PRIVATE" if view["private"] else "PUBLIC",
                            "repositoryTopics": [{"name": topic} for topic in target.api("GET", "topics")["topics"] or []]},
                           options.json)

    # --- pull requests -----------------------------------------------------------------------

    def pull(self, number, attempts=4, pause=1.5):
        """A pull request, once Forgejo has worked out whether it merges.

        It answers mergeable=false both for a conflict and while the check still runs, right after a push. So a
        false is asked again for a few seconds before it is believed.
        """
        for attempt in range(attempts):
            pull = self.api("GET", f"pulls/{number}")

            if pull["mergeable"] or pull["state"] != "open" or pull["draft"] or attempt == attempts - 1:
                return pull

            time.sleep(pause)

    def pr_list(self, arguments, _text):
        parser = Parser(prog="pr list")
        parser.add_argument("--state", default="open")
        parser.add_argument("--limit", type=int, default=30)
        parser.add_argument("--base")
        parser.add_argument("--search")
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)

        def keep(item):
            return ((options.state != "merged" or item["merged"])
                    and (not options.base or item["base"]["ref"] == options.base))

        state = "closed" if options.state == "merged" else options.state

        return self.select([pull_fields(item) for item in self.list_items("pulls", options, keep, state=state)],
                           options.json)

    def pr_view(self, arguments, _text):
        parser = Parser(prog="pr view")
        parser.add_argument("number", type=int)
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)

        return self.select(pull_fields(self.pull(options.number)), options.json)

    def pr_create(self, arguments, text):
        parser = Parser(prog="pr create")
        parser.add_argument("--title", required=True)
        parser.add_argument("--body-file", required=True, choices=["-"])
        parser.add_argument("--assignee", action="append", default=[])
        parser.add_argument("--draft", action="store_true")
        parser.add_argument("--base")
        options = parser.parse_args(arguments)
        head = self.git("branch", "--show-current").stdout.strip()
        remote = self.git("ls-remote", "--heads", "origin", f"refs/heads/{head}").stdout.split()

        # gh asks what to do about a branch that is not up there; opening it anyway would review something else.
        if not remote or remote[0] != self.git("rev-parse", "HEAD").stdout.strip():
            raise ForgejoError(f"origin does not have the newest commit of {head}: push first")

        return self.api("POST", "pulls", {
            "title": DRAFT_PREFIX + options.title if options.draft else options.title, "body": text, "head": head,
            "base": options.base or self.api("GET", "")["default_branch"],
            "assignees": [self.login(name) for name in options.assignee]})["html_url"]

    def pr_edit(self, arguments, text):
        return self.edit("pr", arguments, text)

    def pr_comment(self, arguments, text):
        return self.issue_comment(arguments, text)

    def pr_reopen(self, arguments, _text):
        parser = Parser(prog="pr reopen")
        parser.add_argument("number", type=int)
        options = parser.parse_args(arguments)
        self.api("PATCH", f"pulls/{options.number}", {"state": "open"})

        return f"reopened #{options.number}"

    def drop_branch(self, pull):
        """What gh's --delete-branch does: the branch on the server, and the local one, stepping off it first.

        A local branch with commits the pull request never had is kept, and so is a fork's.
        """
        head, base = pull["head"], pull["base"]

        if head["repo_id"] != base["repo_id"]:
            return "branch kept: it belongs to a fork"

        if self.git("ls-remote", "--exit-code", "--heads", "origin", f"refs/heads/{head['ref']}").returncode == 0:
            self.api("DELETE", f"branches/{urllib.parse.quote(head['ref'], safe='')}")

        self.git("fetch", "origin", "--prune")
        local = self.git("rev-parse", "--verify", "--quiet", f"refs/heads/{head['ref']}").stdout.strip()

        if not local:
            return f"deleted origin/{head['ref']}"

        if local != head["sha"]:
            return f"deleted origin/{head['ref']}; the local branch has other commits and was kept"

        if self.git("branch", "--show-current").stdout.strip() == head["ref"]:
            if self.git("checkout", base["ref"]).returncode != 0:
                return f"deleted origin/{head['ref']}; could not leave the local branch, it was kept"

            self.git("pull", "--ff-only")

        deleted = self.git("branch", "-D", head["ref"]).returncode == 0

        return f"deleted {head['ref']}, here and on origin" if deleted \
            else f"deleted origin/{head['ref']}; the local branch is in use and was kept"

    def pr_close(self, arguments, _text):
        parser = Parser(prog="pr close")
        parser.add_argument("number", type=int)
        parser.add_argument("--delete-branch", action="store_true")
        options = parser.parse_args(arguments)
        pull = self.api("PATCH", f"pulls/{options.number}", {"state": "closed"})
        closed = f"closed #{options.number} {pull['title']}"

        return f"{closed}\n{self.drop_branch(pull)}" if options.delete_branch else closed

    def pr_merge(self, arguments, _text):
        parser = Parser(prog="pr merge")
        parser.add_argument("number", type=int)
        strategy = parser.add_mutually_exclusive_group(required=True)

        for name in ("merge", "squash", "rebase"):
            strategy.add_argument(f"--{name}", dest="strategy", action="store_const", const=name)

        parser.add_argument("--delete-branch", action="store_true")
        options = parser.parse_args(arguments)
        pull = self.pull(options.number)

        # The commit that was looked at: a push in between makes the server refuse instead of merging it unseen.
        self.api("POST", f"pulls/{options.number}/merge",
                 {"Do": options.strategy, "head_commit_id": pull["head"]["sha"]})

        return self.drop_branch(pull) if options.delete_branch else None

    # --- CI ----------------------------------------------------------------------------------

    def run_list(self, arguments, _text):
        parser = Parser(prog="run list")
        parser.add_argument("--branch", required=True)
        parser.add_argument("--limit", type=int, default=20)
        parser.add_argument("--json", required=True)
        options = parser.parse_args(arguments)

        # A run for a pull request carries "#12" where one for a push carries the branch.
        pulls = self.pages("pulls", lambda item: item["head"]["ref"] == options.branch, state="open")
        refs = {options.branch, *(f"#{item['number']}" for item in pulls)}
        runs, page = [], 1

        while len(runs) < options.limit:
            items = self.api("GET", "actions/runs", page=page, limit=PAGE)["workflow_runs"] or []
            runs += [item for item in items if item["prettyref"] in refs]
            page += 1

            if not items:
                break

        return self.select([run_fields(item) for item in runs[:options.limit]], options.json)

    def run_watch(self, arguments, _text):
        parser = Parser(prog="run watch")
        parser.add_argument("run", type=int)
        parser.add_argument("--interval", type=int, default=3)
        options = parser.parse_args(arguments)

        while self.api("GET", f"actions/runs/{options.run}")["status"] not in FINISHED:
            time.sleep(options.interval)

    def tasks(self, run_id):
        """The jobs of a run. Listed for the whole repository, newest first, and told apart by the run's number."""
        number = self.api("GET", f"actions/runs/{run_id}")["index_in_repo"]
        found, page = [], 1

        while items := self.api("GET", "actions/tasks", page=page, limit=PAGE)["workflow_runs"]:
            found += [item for item in items if item["run_number"] == number]
            page += 1

            if min(item["run_number"] for item in items) < number:
                break

        return found

    def jobs(self, run_id):
        # The API knows no steps, so each job is one: its whole duration.
        return [{"name": task["name"], "steps": [{
            "name": "(whole job)", "started_at": task["run_started_at"], "completed_at": task["updated_at"],
            "conclusion": task["status"]}]} for task in self.tasks(run_id) if task["status"] in FINISHED]

    def run_view(self, arguments, _text):
        parser = Parser(prog="run view")
        parser.add_argument("run", type=int)
        parser.add_argument("--log-failed", action="store_true")
        options = parser.parse_args(arguments)
        address = self.api("GET", f"actions/runs/{options.run}")["html_url"]

        if options.log_failed:
            return f"Forgejo's API has no logs; read them at {address}"

        return "\n".join([address, *(f"  {task['status']:<10} {task['name']}" for task in self.tasks(options.run))])

    def run_rerun(self, arguments, _text):
        parser = Parser(prog="run rerun")
        parser.add_argument("run", type=int)
        parser.add_argument("--failed", action="store_true")
        options = parser.parse_args(arguments)
        address = self.api("GET", f"actions/runs/{options.run}")["html_url"]

        raise ForgejoError(f"Forgejo's API cannot start a run again; the button is at {address}")
