#!/usr/bin/env python3
"""Check the specifications against docs/writing-specs.md.

Usage: python3 scripts/check_specs.py [file ...]    (default: all specifications and the coverage table)

These are the rules a script can decide. The full ASD-STE100 dictionary and grammar rules need a reader.
"""

from pathlib import Path
import re
import sys

MAX_WORDS = 25
MAX_SENTENCES = 6
# A word that is not approved, and what to write as an alternative. Not a copy of the ASD-STE100 dictionary.
WORDS = {
    "should": "must", "may": "can", "might": "can", "ensure": "make sure", "ensures": "make sure",
    "utilize": "use", "utilizes": "use", "via": "through", "prior to": "before", "perform": "do",
    "performs": "does", "performed": "done", "whether": "if", "however": "but", "begin": "start",
    "begins": "starts", "obtain": "get", "obtains": "gets", "allow": "let", "allows": "lets",
    "verify": "make sure", "verifies": "makes sure", "provide": "give", "provides": "gives",
    "require": "it is necessary", "requires": "it is necessary", "additional": "more",
    "in order to": "to", "attempts to": "tries to",
    "e.g.": "for example", "i.e.": "that is", "etc.": "a full list",
}
CONTRACTION = re.compile(r"\b\w+(?:n['’]t|['’](?:ll|re|ve|d|m))\b|\b(?:it|that|there|what|who|let|he|she|here)['’]s\b", re.I)
WORD_PATTERN = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, WORDS), key=len, reverse=True)) + r")(?![\w-])", re.I)
LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")


def slug(heading):
    """The anchor GitHub gives to a heading."""
    text = LINK.sub(r"\1", heading).replace("`", "").strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def prose(text):
    """Each fenced block is blanked so that the line numbers stay."""
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            yield number, ""
        else:
            yield number, "" if fenced else line


def anchors(path):
    found, seen = set(), {}
    for _, line in prose(path.read_text(encoding="utf-8")):
        if match := re.match(r"#{1,6}\s+(.*)", line):
            name = slug(match[1])
            count = seen.get(name, 0)
            seen[name] = count + 1
            found.add(f"{name}-{count}" if count else name)
    return found


def cells(row):
    """The text of each cell in a table row. The row below the heading has none."""
    for cell in re.split(r"(?<!\\)\|", row.strip("|")):
        if cell.strip() and not re.fullmatch(r"[\s:|-]+", cell):
            yield cell.strip()


def blocks(text):
    """(line, text) for each paragraph, list item and table cell."""
    start, held = 0, []

    def flush():
        if held:
            yield start, " ".join(held)
            held.clear()

    for number, line in prose(text):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            yield from flush()
        elif stripped.startswith("|"):
            yield from flush()
            yield from ((number, cell) for cell in cells(stripped))
        else:
            item = re.match(r"(?:>\s*)?(?:[-*+]|\d+\.)\s+(.*)", stripped)
            if item:
                yield from flush()
                stripped = item[1]
            if not held:
                start = number
            held.append(stripped)
    yield from flush()


def plain(text):
    """Code, quoted interface text and link targets are technical names: each is one word."""
    text = re.sub(r"`+[^`]*`+", "CODE", text)
    text = LINK.sub(r"\1", text)
    text = re.sub(r"“[^”]*”|\"[^\"]*\"", "QUOTE", text)
    text = re.sub(r"https?://\S+", "URL", text)
    return text.replace("**", "").replace("__", "")


def sentences(text):
    text = re.sub(r"\b(vs|No|Dr|Mr|Ms)\.", r"\1", text)
    return [s for s in re.split(r"(?<=[.!?:])[)*_”\"]*\s+(?=[\"“(*_A-Z0-9])", text) if re.search(r"\w", s)]


def check_text(text):
    for line, block in blocks(text):
        block = plain(block)
        found = sentences(block)
        if len(found) > MAX_SENTENCES:
            yield line, f"The paragraph has {len(found)} sentences. The maximum is {MAX_SENTENCES}."
        for sentence in found:
            count = len([w for w in sentence.split() if re.search(r"\w", w)])
            if count > MAX_WORDS:
                yield line, f"The sentence has {count} words. The maximum is {MAX_WORDS}: {sentence[:60]}…"
        if ";" in block:
            yield line, "Do not use a semicolon. Write two sentences."
        if match := CONTRACTION.search(block):
            yield line, f"Do not use the contraction “{match[0]}”."
        for match in WORD_PATTERN.finditer(block):
            yield line, f"Do not use “{match[0]}”. Use “{WORDS[match[0].lower()]}” or write the sentence again."


def check_links(path, text):
    for line, content in prose(text):
        for _, target in LINK.findall(re.sub(r"`[^`]*`", "", content)):
            if re.match(r"[a-z]+:", target):
                continue
            name, _, anchor = target.partition("#")
            linked = (path.parent / name).resolve() if name else path
            if not linked.exists():
                yield line, f"The link target {target} does not exist."
            elif anchor and linked.suffix == ".md" and anchor not in anchors(linked):
                yield line, f"The link target {target} has no such heading."


def check_file(path):
    text = path.read_text(encoding="utf-8")
    body = "\n".join(line for _, line in prose(text))
    if not re.search(r"^```mermaid", text, re.M):
        yield 1, "Add a Mermaid diagram."
    if not re.search(r"^\*\*Status\*\*", body, re.M):
        yield 1, "Add a line that starts with **Status**."
    if not re.search(r"\bUS-\d\d\b", body):
        yield 1, "Name at least one user story."
    if not re.search(r"^## Acceptance criteria", body, re.M):
        yield 1, "Add the heading ## Acceptance criteria."
    yield from check_text(text)
    yield from check_links(path, text)


def check_coverage(root):
    """docs/specs/README.md names each specification and each source file of the app."""
    index = root / "docs/specs/README.md"
    if not index.exists():
        yield index, 1, "The coverage table does not exist."
        return
    text = index.read_text(encoding="utf-8")
    yield from ((index, line, message) for line, message in [*check_text(text), *check_links(index, text)])
    for spec in specifications(root):
        if f"]({spec.name})" not in text:
            yield index, 1, f"The table does not name {spec.name}."
    sources = [*root.glob("*.py"), *root.glob("engine/*.py"), *root.glob("worker/*.py"),
               *root.glob("desktop/*.swift"), *root.glob("desktop/*.py"), *root.glob("ui/*.js"),
               *root.glob("ui/*.html"), *root.glob("ui/*.css"), *root.glob("scripts/*"), *root.glob("deploy/*.sh"),
               *root.glob("evals/*.py"), *root.glob("prompts/*"), *root.glob("tests/test_*"),
               *root.glob(".github/workflows/*.yml")]
    for source in sorted(sources):
        name = source.relative_to(root).as_posix()
        if source.is_file() and ".min." not in name and f"`{name}`" not in text:
            yield index, 1, f"The table does not name {name}. Which specification covers it?"


def check_references(root):
    """Links from the other documents and spec references in the code go to headings that exist."""
    for path in [root / "README.md", root / "AGENTS.md", *root.glob("docs/*.md")]:
        yield from ((path, line, message) for line, message in check_links(path, path.read_text(encoding="utf-8")))
    headings = {spec.name: anchors(spec) for spec in specifications(root)}
    for path in [*root.glob("*.py"), *root.glob("engine/*.py"), *root.glob("worker/*.py"), *root.glob("prompts/*.py"),
                 *root.glob("tests/*.py"),
                 *root.glob("ui/*.js"), *root.glob("desktop/*.swift")]:
        if ".min." in path.name:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for name, anchor in re.findall(r"([\w-]+\.md)#([\w-]+)", line):
                if name in headings and anchor not in headings[name]:
                    yield path, number, f"{name} has no heading for #{anchor}."


def specifications(root):
    return [p for p in sorted((root / "docs/specs").glob("*.md")) if p.name != "README.md"]


def check_repository(root):
    for path in [*specifications(root), root / "docs/writing-specs.md"]:
        if path.name == "writing-specs.md":
            found = check_links(path, path.read_text(encoding="utf-8")) if path.exists() else [(1, "The file does not exist.")]
        else:
            found = check_file(path)
        yield from ((path, line, message) for line, message in found)
    yield from check_coverage(root)
    yield from check_references(root)


if __name__ == "__main__":
    base = Path(__file__).resolve().parents[1]
    if sys.argv[1:]:
        problems = [(Path(name), line, m) for name in sys.argv[1:] for line, m in check_file(Path(name).resolve())]
    else:
        problems = list(check_repository(base))
    for file, line_number, problem in problems:
        print(f"{file}:{line_number}: {problem}")
    print(f"{len(problems)} problems")
    sys.exit(bool(problems))
