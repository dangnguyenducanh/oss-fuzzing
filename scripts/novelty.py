#!/usr/bin/env python3
"""Novelty check (SPEC 5.7 step 8), read-only against the upstream project's public tracker.

  python scripts/novelty.py fetch                 download all issues and all published security advisories of libgme/game-music-emu with the
                                                  authenticated `gh` CLI (read-only calls) into private/upstream/{issues,advisories}.json
  python scripts/novelty.py search TERM [TERM ...]  list the issues and advisories whose text contains every TERM (case-insensitive), with the
                                                  first matching line of each, so a root cause can be compared with what is already public
  python scripts/novelty.py show ID               print one issue (#123) or advisory (GHSA-xxxx) in full

Nothing is written to GitHub: `gh issue list`, `gh api .../security-advisories` (GET) only. The downloaded text is untrusted data; it is only read and
searched here. Search is plain substring matching on function names, file names and phrases taken from the root cause; the verdict is made by reading
the hits (a keyword hit is not a duplicate until the described code path is the same). The files live in private/ because the comparison notes next
to them name unfixed locations; the issue texts themselves are public.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP = os.path.join(ROOT, "private", "upstream")
REPO = "libgme/game-music-emu"


def fetch():
    os.makedirs(UP, exist_ok=True)
    out = subprocess.run(["gh", "issue", "list", "-R", REPO, "--state", "all", "--limit", "1000", "--json", "number,title,state,createdAt,labels,body"],
                         check=True, capture_output=True, text=True).stdout
    open(os.path.join(UP, "issues.json"), "w").write(out)
    adv = subprocess.run(["gh", "api", f"repos/{REPO}/security-advisories", "--paginate"], check=True, capture_output=True, text=True).stdout
    open(os.path.join(UP, "advisories.json"), "w").write(adv)
    print(f"{len(json.loads(out))} issues, {len(json.loads(adv))} advisories saved to {UP}")


def load_docs(up=UP):
    """[(id, state, title, text)] for issues (id '#n') and advisories (id 'GHSA-...')."""
    docs = []
    for i in json.load(open(os.path.join(up, "issues.json"))):
        docs.append((f"#{i['number']}", i.get("state", ""), i["title"], i["title"] + "\n" + (i.get("body") or "")))
    for a in json.load(open(os.path.join(up, "advisories.json"))):
        docs.append((a["ghsa_id"], a.get("state", ""), a["summary"], a["summary"] + "\n" + (a.get("description") or "")))
    return docs


def search(docs, terms):
    """Documents that contain every term (case-insensitive). Returns [(id, state, title, first line holding the first term)]."""
    low = [t.lower() for t in terms]
    hits = []
    for did, state, title, text in docs:
        t = text.lower()
        if all(x in t for x in low):
            line = next((ln.strip() for ln in text.splitlines() if low[0] in ln.lower()), "")
            hits.append((did, state, title, line[:200]))
    return hits


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "fetch":
        fetch()
    elif len(sys.argv) >= 3 and sys.argv[1] == "search":
        for h in search(load_docs(), sys.argv[2:]):
            print(f"{h[0]:22s} {h[1]:10s} {h[2][:70]}\n    {h[3]}")
    elif len(sys.argv) == 3 and sys.argv[1] == "show":
        for did, state, title, text in load_docs():
            if did.lower() == sys.argv[2].lower():
                print(did, state, title, "\n", text)
    else:
        print(__doc__)
        sys.exit(2)
