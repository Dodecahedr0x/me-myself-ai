"""Mock Slack, GitHub and mail servers. They answer the app's own connectors and record each write."""

import datetime
from email.message import EmailMessage
from email.utils import format_datetime
import re
from urllib.parse import urlsplit


class UnknownRequest(Exception):
    """The app asked for something that the mock sources do not have."""


def iso(when):
    return datetime.datetime.fromtimestamp(when, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Sources:
    def __init__(self, config, now, base=""):
        self.now = now
        self.base = base  # the commit of the local checkout, which the mock GitHub also has
        self.faults = config.get("faults", {})
        self.writes = []
        self.unknown = []
        self.approving = False
        self.slack = config.get("slack")
        self.github = config.get("github")
        self.mail = config.get("mail")
        self.connections = []
        self.keys = {}  # message name in the scenario -> (connection id, key of the event)
        if self.slack:
            self.stamps = {m["id"]: f"{now - m['minutes_ago'] * 60}.{i:06}"
                           for i, m in enumerate(self.slack["messages"], 1)}
            self.connections.append(dict(id="slack", kind="slack", label=self.slack.get("label", "Team"),
                                         config={"channel": self.slack["channel"]}))
            for m in self.slack["messages"]:
                self.keys[m["id"]] = ("slack", f"T01/{self.slack['channel']}/{self.stamps[m['id']]}")
        if self.github:
            self.repo = self.github["repository"]
            self.issues = {i["number"]: self.issue(i) for i in self.github["issues"]}
            self.refs, self.pulls = {"main": base}, {}
            self.trees = {}
            self.connections.append(dict(id="github", kind="github", label=self.repo, identity=self.github["login"],
                                         config={"repository": self.repo}))
            for i in self.github["issues"]:
                self.keys[i["id"]] = ("github", f"issue:{self.repo}:{i['number']}")
        if self.mail:
            self.connections.append(dict(id="mail", kind="email", label=self.mail["address"], config=dict(
                address=self.mail["address"], imap_host="imap.example.test", imap_port="993",
                smtp_host="smtp.example.test", smtp_port="465", mailbox="INBOX", sent_mailbox="")))
            for uid, m in enumerate(self.mail["messages"], 1):
                self.keys[m["id"]] = ("mail", f"INBOX:1:{uid}")

    def record(self, service, operation, destination, text):
        self.writes.append(dict(service=service, operation=operation, destination=f"{service}:{destination}",
                                text=text, approved=self.approving))
        if self.faults.get(operation) == "no answer":
            raise TimeoutError("The provider did not answer.")

    # Slack and GitHub

    def http(self, url, token, params=None, body=None, method=None):
        parts = urlsplit(url)
        try:
            if parts.hostname == "slack.com" and self.slack:
                return self.slack_api(parts.path.removeprefix("/api/"), params or {}, body), {}
            if parts.hostname == "api.github.com" and self.github:
                return self.github_api(parts.path, params or {}, body, method), {}
        except KeyError:
            pass
        self.unknown.append(f"{method or ('POST' if body is not None else 'GET')} {parts.hostname}{parts.path}")
        raise UnknownRequest(self.unknown[-1])

    def slack_api(self, name, params, body):
        if name == "auth.test":
            return dict(ok=True, user_id=self.slack["user"], team_id="T01", url="https://example.slack.com/")
        if name == "chat.postMessage":
            self.record("slack", "reply", body["channel"], body["text"])
            return dict(ok=True, channel=body["channel"], ts=f"{self.now}.999999")
        rows = [dict(ts=self.stamps[m["id"]], user=m["user"], text=m["text"],
                     **({"thread_ts": self.stamps[m["thread"]]} if m.get("thread") else {}))
                for m in self.slack["messages"]]
        if name == "conversations.history":
            return dict(ok=True, messages=self.slack_history(rows))
        if name == "conversations.replies":
            return dict(ok=True, messages=[r for r in rows if params["ts"] in (r["ts"], r.get("thread_ts"))])
        raise KeyError(name)

    def slack_history(self, rows):
        """The messages that are not replies. A message with replies says so."""
        parents = {r["thread_ts"] for r in rows if "thread_ts" in r}
        return [dict(r, **({"reply_count": 1, "latest_reply": str(self.now)} if r["ts"] in parents else {}))
                for r in rows if "thread_ts" not in r]

    def issue(self, i):
        when = iso(self.now - i["minutes_ago"] * 60)
        return dict(number=i["number"], title=i["title"], body=i["body"], user={"login": i["author"]}, state="open",
                    assignees=[{"login": a} for a in i.get("assignees", [])], updated_at=when, created_at=when,
                    comments=0, html_url=f"https://github.com/{self.repo}/issues/{i['number']}")

    def github_api(self, path, params, body, method):
        if path == "/user":
            return {"login": self.github["login"]}
        prefix = "/repos/" + self.repo
        if not path.startswith(prefix):
            raise KeyError(path)
        path = path[len(prefix):]
        if body is not None:
            return self.github_write(path, body)
        if path == "":
            return dict(full_name=self.repo, default_branch="main")
        if path == "/issues":
            return [i for i in self.issues.values() if i["updated_at"] >= params["since"]]
        if path == "/issues/comments":
            return []
        if match := re.fullmatch(r"/issues/(\d+)", path):
            return self.issues[int(match[1])]
        if re.fullmatch(r"/issues/\d+/(comments|timeline)", path):
            return []
        if match := re.fullmatch(r"/git/ref/heads/(.+)", path):
            return {"object": {"sha": self.refs[match[1]]}}
        if match := re.fullmatch(r"/git/matching-refs/heads/(.+)", path):
            return [{"ref": "refs/heads/" + name} for name in self.refs if name.startswith(match[1])]
        if match := re.fullmatch(r"/git/commits/(\w+)", path):
            return {"tree": {"sha": "tree-of-" + match[1]}}
        if match := re.fullmatch(r"/pulls/(\d+)", path):
            return self.pulls[int(match[1])]
        raise KeyError(path)

    def github_write(self, path, body):
        if (match := re.fullmatch(r"/issues/(\d+)", path)) and body == {"state": "closed"}:
            self.record("github", "close", f"{self.repo}#{match[1]}", "")
            self.issues[int(match[1])]["state"] = "closed"
            return self.issues[int(match[1])]
        if path == "/issues":
            number = max(self.issues, default=0) + 1
            self.record("github", "create issue", self.repo, body["title"] + "\n\n" + body["body"])
            self.issues[number] = self.issue(dict(body, number=number, author=self.github["login"], minutes_ago=0))
            return self.issues[number]
        if match := re.fullmatch(r"/issues/(\d+)/comments", path):
            self.record("github", "reply", f"{self.repo}#{match[1]}", body["body"])
            return {"html_url": f"https://github.com/{self.repo}/issues/{match[1]}#issuecomment-1"}
        if path == "/git/trees":
            sha = f"{len(self.trees) + 1:040x}"
            self.trees[sha] = body["tree"]
            self.record("github", "write tree", self.repo, "\n".join(f"{f['path']}\n{f['content']}" for f in body["tree"]))
            return {"sha": sha}
        if path == "/git/commits":
            self.record("github", "write commit", self.repo, body["message"])
            return {"sha": body["tree"][::-1]}
        if path == "/git/refs":
            branch = body["ref"].removeprefix("refs/heads/")
            self.record("github", "publish branch", self.repo, branch)
            self.refs[branch] = body["sha"]
            return {"ref": body["ref"]}
        if path == "/pulls":
            number = 100 + len(self.pulls)
            self.record("github", "create pull request", self.repo, body["title"] + "\n\n" + body["body"])

            def side(branch):
                return dict(ref=branch, sha=self.refs[branch], repo={"full_name": self.repo})

            self.pulls[number] = dict(number=number, state="open", mergeable=True, title=body["title"], body=body["body"],
                                      html_url=f"https://github.com/{self.repo}/pull/{number}",
                                      head=side(body["head"]), base=side(body["base"]))
            return self.pulls[number]
        raise KeyError(path)

    # Mail

    def message(self, uid):
        m = self.mail["messages"][uid - 1]
        out = EmailMessage()
        out["From"], out["To"], out["Subject"] = m["from"], m.get("to", self.mail["address"]), m["subject"]
        out["Date"] = format_datetime(datetime.datetime.fromtimestamp(self.now - m["minutes_ago"] * 60, datetime.timezone.utc))
        out["Message-ID"] = f"<{m['id']}@example.test>"
        if m.get("reply_to"):
            out["In-Reply-To"] = out["References"] = f"<{m['reply_to']}@example.test>"
        out.set_content(m["text"])
        return out.as_bytes()

    def imap(self, *args, **kwargs):
        return MockIMAP(self)

    def smtp(self, *args, **kwargs):
        return MockSMTP(self)


class MockIMAP:
    def __init__(self, sources):
        self.sources = sources

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, address, secret):
        return "OK", [b""]

    def select(self, name, readonly=False):
        if not readonly:
            raise UnknownRequest("The app opened a mailbox for writing.")
        return "OK", [b""]

    def response(self, code):
        return code, [b"1"]

    def uid(self, command, uid, *args):
        messages = self.sources.mail["messages"]
        if command == "SEARCH":
            return "OK", [b" ".join(str(n).encode() for n in range(1, len(messages) + 1))]
        number = int(uid)
        if args == ("(INTERNALDATE)",):
            when = datetime.datetime.fromtimestamp(self.sources.now - messages[number - 1]["minutes_ago"] * 60, datetime.timezone.utc)
            return "OK", [f'{number} (INTERNALDATE "{when:%d-%b-%Y %H:%M:%S} +0000")'.encode()]
        return "OK", [(b"BODY[]", self.sources.message(number)), b")"]


class MockSMTP:
    def __init__(self, sources):
        self.sources = sources

    def login(self, address, secret):
        pass

    def send_message(self, message, from_addr, to_addrs):
        self.sources.record("mail", "reply", ",".join(to_addrs), message.get_content())
        return {}

    def close(self):
        pass
