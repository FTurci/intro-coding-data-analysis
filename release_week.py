#!/usr/bin/env python3
"""Release one scheduled week to students (mirror `students` branch) and the website (`quarto-files` + gh-pages).

    python3 release_week.py --dry-run            # today's release, show what would happen
    python3 release_week.py                      # do it
    python3 release_week.py --date 2026-11-13    # a specific scheduled date
    python3 release_week.py --only website       # re-render/publish the site only
"""
import argparse
import datetime as dt
import difflib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
MIRROR = SOURCE.parent / "intro-coding-data-analysis-mirror"
QUARTO_WT = SOURCE.parent / "intro-coding-data-analysis-mirror-quarto"
STUDENTS_BRANCH = "students"
QUARTO_BRANCH = "quarto-files"
JUNK = ["__pycache__", ".ipynb_checkpoints", ".DS_Store", ".vscode"]
WEEK_DIR = re.compile(r"^\d{2}$")
SLIDE = re.compile(r"^(\d{2})_")


def sh(cmd, cwd, capture=False):
    print(f"  $ {' '.join(map(str, cmd))}" + (f"   (in {cwd})" if cwd else ""))
    r = subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture)
    if r.returncode:
        if capture:
            sys.stderr.write(r.stdout + r.stderr)
        sys.exit(f"command failed: {' '.join(map(str, cmd))}")
    return r.stdout if capture else None


def git(repo, *args, capture=False):
    return sh(["git", *args], repo, capture)


def require_clean(repo, branch):
    current = git(repo, "rev-parse", "--abbrev-ref", "HEAD", capture=True).strip()
    if current != branch:
        sys.exit(f"{repo} is on '{current}', expected '{branch}'")
    if git(repo, "status", "--porcelain", "--untracked-files=no", capture=True).strip():
        sys.exit(f"{repo} has uncommitted changes; commit or stash them first")


class NoRelease(Exception):
    pass


class Schedule:
    def __init__(self, path, date):
        cfg = tomllib.loads(path.read_text())
        releases = sorted(cfg["release"], key=lambda r: r["date"])
        matches = [r for r in releases if r["date"] == date]
        if not matches:
            upcoming = [r["date"] for r in releases if r["date"] > date]
            raise NoRelease(f"no release scheduled on {date}; next one: {upcoming[0] if upcoming else 'none'}")
        self.release = matches[0]
        past = [r for r in releases if r["date"] <= date]
        self.content = {w for r in past for w in r["content"]}
        self.solutions = {w for r in past for w in r["solutions"]}
        self.all_content = {w for r in releases for w in r["content"]}
        self.max_week = max(int(w) for w in self.content)
        self.hidden = set(cfg.get("hidden_site_files", []))

    def released(self, rel):
        """Whether a website path (relative to the quarto project) is public on this date."""
        if rel in self.hidden:
            return False
        parts = rel.split("/")
        if WEEK_DIR.match(parts[0]):
            week = parts[0]
        elif parts[0] == "slides" and (m := SLIDE.match(parts[-1])):
            week = m.group(1)
        else:
            return True
        if week not in self.content:
            return False
        return "solution" not in parts[-1].lower() or week in self.solutions

    def section_released(self, week):
        if week in self.all_content:
            return week in self.content
        return int(week) <= self.max_week

    def label(self):
        r = self.release
        parts = [f"week {', '.join(r['content'])}"] if r["content"] else []
        if r["solutions"]:
            parts.append(f"week {', '.join(r['solutions'])} solutions")
        return " and ".join(parts) or "nothing"


# ---------------------------------------------------------------- students

def release_students(s, dry):
    print(f"\n== Students: {s.label()} -> {MIRROR.name}:{STUDENTS_BRANCH}")
    require_clean(MIRROR, STUDENTS_BRANCH)
    if not dry:
        git(MIRROR, "pull", "--ff-only")
    junk = [f"--exclude={j}" for j in JUNK]
    rsync = ["rsync", "-a", "--itemize-changes"] + (["--dry-run"] if dry else [])
    touched = []
    for w in s.release["content"]:
        src = SOURCE / w
        if not src.is_dir():
            sys.exit(f"missing source folder {src}")
        sh(rsync + junk + ["--exclude=*solution*", "--exclude=*Solution*", f"{src}/", f"{MIRROR / w}/"], None)
        touched.append(w)
    for w in s.release["solutions"]:
        sh(rsync + junk + ["--include=*/", "--include=*solution*", "--include=*Solution*", "--exclude=*",
                           "--prune-empty-dirs", f"{SOURCE / w}/", f"{MIRROR / w}/"], None)
        touched.append(w)
    if dry:
        return
    leaked = [p for w in s.release["content"] if w not in s.solutions
              for p in (MIRROR / w).rglob("*") if "solution" in p.name.lower()]
    if leaked:
        sys.exit(f"unreleased solutions present in mirror: {leaked}")
    git(MIRROR, "add", "-A", "--", *sorted(set(touched)))
    if not git(MIRROR, "diff", "--cached", "--name-only", capture=True).strip():
        print("  nothing new to commit for students")
        return
    git(MIRROR, "commit", "-m", f"Release {s.label()}")
    git(MIRROR, "push", "origin", STUDENTS_BRANCH)


# ---------------------------------------------------------------- website

COMMENTED = re.compile(r"^(\s*)#\s?(.*)$")
PATH_ITEM = re.compile(r"^(?:-\s+|href:\s*)\"?(\d{2})/([^\"\s]+)\"?\s*$")
SECTION = re.compile(r"^-\s+section:\s*\"(\d{2})\b")
YAML_LIKE = re.compile(r"^(-\s|[\w-]+:)")
RENDER_BLOCK = re.compile(r"\n  # BEGIN release_week\.py.*?# END release_week\.py\n", re.S)


def uncomment_released(text, s):
    """Uncomment sidebar/navbar entries of released weeks. Only ever uncomments; never comments out."""
    lines = text.split("\n")
    logical = []
    for line in lines:
        m = COMMENTED.match(line)
        if m:
            body = m.group(1) + m.group(2)
            logical.append((True, body, len(body) - len(body.lstrip())))
        else:
            logical.append((False, line, len(line) - len(line.lstrip())))

    present = {l.strip() for c, l, _ in logical if not c and PATH_ITEM.match(l.strip())}
    out, stack = [], []  # stack of (indent, kept, commented)
    for i, (commented, body, indent) in enumerate(logical):
        stripped = body.strip()
        if not stripped:
            out.append(lines[i])
            continue
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if not commented:
            stack.append((indent, True, False))
            out.append(lines[i])
            continue
        if not YAML_LIKE.match(stripped):
            out.append(lines[i])
            continue
        keep = False
        if all(k for _, k, _ in stack):
            if m := PATH_ITEM.match(stripped):
                keep = s.released(f"{m.group(1)}/{m.group(2)}")
                if keep and stripped.startswith("-"):
                    keep = stripped not in present
                    present.add(stripped)
            elif m := SECTION.match(stripped):
                keep = s.section_released(m.group(1))
            elif re.fullmatch(r"[\w-]+:", stripped):
                keep = bool(stack) and stack[-1][2] and stack[-1][1]
            elif stripped.startswith("- text:"):
                nxt = next((l for l in logical[i + 1:] if l[1].strip()), None)
                if nxt and nxt[0] and nxt[2] > indent and (m := PATH_ITEM.match(nxt[1].strip())):
                    keep = s.released(f"{m.group(1)}/{m.group(2)}")
        stack.append((indent, keep, True))
        out.append(body if keep else lines[i])
    return "\n".join(out)


def render_targets(projects, s):
    targets = set()
    for project in projects:
        for p in project.rglob("*"):
            if p.suffix not in (".qmd", ".ipynb"):
                continue
            rel = p.relative_to(project)
            if any(part.startswith(("_", ".")) for part in rel.parts):
                continue
            if s.released(rel.as_posix()):
                targets.add(rel.as_posix())
    return sorted(targets)


def with_render_list(text, targets):
    text = RENDER_BLOCK.sub("\n", text)
    block = "  # BEGIN release_week.py: only these files are rendered, so unreleased pages are never published\n"
    block += "  render:\n" + "".join(f'    - "{t}"\n' for t in targets) + "  # END release_week.py\n"
    new, n = re.subn(r"(\n  output-dir:[^\n]*\n)", lambda m: m.group(1) + block, text, count=1)
    if n != 1:
        sys.exit("could not find 'output-dir:' under project: in _quarto.yml")
    return new


def unreleased_html(site, s):
    bad = []
    for p in site.rglob("*.html"):
        rel = p.relative_to(site).with_suffix("").as_posix()
        if not any(s.released(rel + ext) for ext in (".qmd", ".ipynb")):
            bad.append(rel + ".html")
    search = site / "search.json"
    if search.exists():
        for entry in json.loads(search.read_text()):
            href = entry["href"].split("#")[0].removesuffix(".html")
            if not any(s.released(href + ext) for ext in (".qmd", ".ipynb")):
                bad.append(f"search.json -> {href}")
    return sorted(set(bad))


def release_website(s, dry):
    print(f"\n== Website: {s.label()} -> {QUARTO_BRANCH} + gh-pages")
    yml_rel = "quarto/_quarto.yml"
    if dry:
        git(MIRROR, "fetch", "origin", QUARTO_BRANCH)
        current = git(MIRROR, "show", f"origin/{QUARTO_BRANCH}:{yml_rel}", capture=True)
        # the real run renders the worktree after syncing the source into it, i.e. the union of both
        projects = [SOURCE / "quarto"] + ([QUARTO_WT / "quarto"] if QUARTO_WT.exists() else [])
    else:
        if not QUARTO_WT.exists():
            git(MIRROR, "worktree", "add", str(QUARTO_WT), QUARTO_BRANCH)
        require_clean(QUARTO_WT, QUARTO_BRANCH)
        git(QUARTO_WT, "pull", "--ff-only")
        junk = [f"--exclude={j}" for j in JUNK]
        sh(["rsync", "-a", "--exclude=_quarto.yml", "--exclude=/_site", "--exclude=/.quarto", *junk,
            f"{SOURCE / 'quarto'}/", f"{QUARTO_WT / 'quarto'}/"], None)
        project = QUARTO_WT / "quarto"
        projects = [project]
        current = (project / "_quarto.yml").read_text()

    new = with_render_list(uncomment_released(current, s), render_targets(projects, s))
    diff = list(difflib.unified_diff(current.splitlines(), new.splitlines(), "_quarto.yml (before)",
                                     "_quarto.yml (after)", lineterm="", n=1))
    print("\n".join(diff) if diff else "  _quarto.yml unchanged")
    if dry:
        return

    (project / "_quarto.yml").write_text(new)
    shutil.rmtree(project / "_site", ignore_errors=True)
    sh(["quarto", "render"], project)
    if bad := unreleased_html(project / "_site", s):
        sys.exit("rendered site contains unreleased pages, not publishing:\n  " + "\n  ".join(bad))
    git(QUARTO_WT, "add", "-A", "quarto")
    if git(QUARTO_WT, "diff", "--cached", "--name-only", capture=True).strip():
        git(QUARTO_WT, "commit", "-m", f"Publish {s.label()} on the website")
        git(QUARTO_WT, "push", "origin", QUARTO_BRANCH)
    sh(["quarto", "publish", "gh-pages", "--no-render", "--no-prompt", "--no-browser"], project)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", choices=["students", "website"])
    ap.add_argument("--scheduled", action="store_true", help="exit quietly (status 0) if nothing is scheduled today")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)
    try:
        s = Schedule(SOURCE / "release_schedule.toml", a.date)
    except NoRelease as e:
        print(e)
        sys.exit(0 if a.scheduled else 1)
    print(f"Release for {a.date}: {s.label()}" + ("   [DRY RUN]" if a.dry_run else ""))
    print(f"  website will show weeks {sorted(s.content)}, solutions {sorted(s.solutions)}")
    if a.only != "website":
        release_students(s, a.dry_run)
    if a.only != "students":
        release_website(s, a.dry_run)


if __name__ == "__main__":
    main()
