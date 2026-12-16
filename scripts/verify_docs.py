#!/usr/bin/env python3
"""Documentation & workflow hygiene gate for fermix-lang/.github.

Zero external runtime dependencies (Python 3.11+ standard library only):
1. All Markdown files are non-empty, contain no broken relative links or empty
   link targets, and contain no obvious leftover placeholders.
2. Bilingual profile/README.md and profile/README.zh-CN.md keep matching H2
   section counts, single well-ordered AUTO markers, all 4 core repo links,
   matching `fermix#NN` references and key ecosystem metrics.
3. Community health files include a Simplified Chinese anchor, and every
   .github/workflows/*.yml sets persist-credentials: false on actions/checkout.
"""

from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS: frozenset[str] = frozenset({".git", ".venv", "__pycache__", "node_modules", "dist"})
AUTO_START = "<!-- AUTO:START -->"
AUTO_END = "<!-- AUTO:END -->"
CORE_REPOS: tuple[str, ...] = ("fermix", "fermix-formal", "fermix-wheels", "fermix-os")
STALE_PROFILE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stale ABI v1.0.1 RC claim", re.compile(r"ABI\s+v1\.0\.1\s+RC|1\.0\.1-rc1")),
    ("stale 20-wheel count", re.compile(r"\b20\s+pure-Fermix|20\s*个纯\s*Fermix")),
    ("stale 12-wheel count", re.compile(r"\b12\s+pure-Fermix|12\s*个纯\s*Fermix")),
    ("stale 7+ wheel count", re.compile(r"\b7\+\s+real-world\s+systems\s+wheels")),
    ("stale M0-M2 fermix-os summary", re.compile(r"\(M0[–-]M2[:：]")),
    (
        "stale Next Stage-1 generic containers",
        re.compile(
            r"\*\*Next[^\n]*(?:Stage-1 native generic containers"
            r"|Stage-1 原生泛型标准库容器)"
        ),
    ),
)

# Community health files that must expose a Simplified Chinese section anchor.
ZH_ANCHOR_FILES: tuple[str, ...] = (
    "CONTRIBUTING.md",
    "SUPPORT.md",
    "SECURITY.md",
    "GOVERNANCE.md",
    "TRADEMARK.md",
    "CODE_OF_CONDUCT.md",
)
ZH_H2_RE = re.compile(r"(?m)^##\s+简体中文\s*$")
FERMIX_REF_RE = re.compile(r"\bfermix#(\d+)\b")
PROFILE_METRIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "compiler versions",
        re.compile(r"\bv\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?\b"),
    ),
    (
        "ABI versions",
        re.compile(r"ABI\s+v\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?"),
    ),
    (
        "formal `.lean` module counts",
        re.compile(
            r"(?<!\d)(\d+)\s*`?\s*(?:个\s*)?(?:已验证\s*)?(?:verified\s+)?"
            r"`?\.lean`?\s*(?:modules?|模块)"
        ),
    ),
    (
        "Stage-1 stdlib module counts",
        re.compile(
            r"(?<!\d)(\d+)\s*`?\s*(?:个\s*)?Stage-1\s*(?:stdlib|标准库)\s*(?:modules?|模块)"
        ),
    ),
    (
        "wheel counts",
        re.compile(
            r"(?<!\d)(\d+)\s*`?\s*(?:个\s*)?(?:已验证\s*)?(?:verified\s+)?"
            r"(?:纯\s*Fermix\s*|pure-Fermix\s+)?(?:systems\s+)?(?:wheels|轮子)"
        ),
    ),
    (
        "kernel module counts",
        re.compile(
            r"(?<!\d)(\d+)\s*`?\s*(?:个\s*)?(?:(?:纯\s*Fermix|pure-Fermix)\s*)"
            r"(?:内核\s*|kernel\s*)?(?:modules?|模块)"
        ),
    ),
)
PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("TODO:", re.compile(r"(?<!public\s)\bTODO\s*:", re.IGNORECASE)),
    (
        "[TODO]/[TBD]/[FIXME]",
        re.compile(r"\[(?:TODO|TBD|FIXME|Insert\b[^\]]*|待补充|待填写)\]", re.IGNORECASE),
    ),
    ("TBD/FIXME/XXX/PLACEHOLDER", re.compile(r"\b(?:TBD|FIXME|XXX|PLACEHOLDER)\b")),
    ("Lorem ipsum", re.compile(r"\bLorem ipsum\b", re.IGNORECASE)),
    ("example.com", re.compile(r"https?://example\.com\b", re.IGNORECASE)),
)

CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\n]*)\)")
H2_HEADING_RE = re.compile(r"(?m)^##\s+(.+)$")
CHECKOUT_USES_RE = re.compile(r"^(\s*)(?:-\s+)?uses:\s*actions/checkout@")


def _iter_markdown_files(root: Path) -> list[Path]:
    result: list[Path] = []
    for path in sorted(root.rglob("*.md")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        result.append(path)
    return result


def _strip_code_and_comments(markdown: str) -> str:
    text = CODE_FENCE_RE.sub("", markdown)
    text = HTML_COMMENT_RE.sub("", text)
    return text


def _normalize_link_target(raw_target: str) -> str:
    target = raw_target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    # Strip optional link title: path "title"
    if " " in target and not target.startswith(("http://", "https://")):
        target = target.split(" ", 1)[0].strip()
    return target


def check_markdown_hygiene(root: Path = ROOT) -> list[str]:
    """Validate non-empty Markdown files, relative links, and placeholder absence."""
    errors: list[str] = []
    for path in _iter_markdown_files(root):
        rel = path.relative_to(root).as_posix()
        content = path.read_text(encoding="utf-8")
        if not content.strip():
            errors.append(f"{rel}: Markdown file must not be empty")
            continue

        prose = _strip_code_and_comments(content)
        prose_no_inline_code = INLINE_CODE_RE.sub("", prose)

        for label, pattern in PLACEHOLDER_PATTERNS:
            if pattern.search(prose_no_inline_code):
                errors.append(f"{rel}: contains leftover placeholder ({label})")

        for match in MD_LINK_RE.finditer(prose_no_inline_code):
            target = _normalize_link_target(match.group(1))
            if not target:
                errors.append(f"{rel}: empty Markdown link target `[]()`")
                continue
            if target.startswith(("#", "http://", "https://", "mailto:")):
                continue

            path_part = target.split("#", 1)[0].split("?", 1)[0]
            if not path_part:
                continue
            decoded = urllib.parse.unquote(path_part)
            resolved = (path.parent / decoded).resolve()
            if not resolved.exists():
                errors.append(f"{rel}: broken relative link `{target}`")

    return errors


def check_profile_parity(root: Path = ROOT) -> list[str]:
    """Verify bilingual profile READMEs share structure, AUTO markers, and core repo links."""
    errors: list[str] = []
    en_path = root / "profile" / "README.md"
    zh_path = root / "profile" / "README.zh-CN.md"
    if not en_path.is_file() or not zh_path.is_file():
        return ["Missing profile/README.md or profile/README.zh-CN.md"]

    en_text = en_path.read_text(encoding="utf-8")
    zh_text = zh_path.read_text(encoding="utf-8")

    for label, text in (("profile/README.md", en_text), ("profile/README.zh-CN.md", zh_text)):
        start_count = text.count(AUTO_START)
        end_count = text.count(AUTO_END)
        if start_count != 1 or end_count != 1:
            errors.append(
                f"{label}: expected exactly 1 {AUTO_START} and 1 {AUTO_END} marker "
                f"(found {start_count} / {end_count})"
            )
        elif text.index(AUTO_END) < text.index(AUTO_START):
            errors.append(f"{label}: {AUTO_END} appears before {AUTO_START}")

        for repo in CORE_REPOS:
            url = f"https://github.com/fermix-lang/{repo}"
            if url not in text:
                errors.append(f"{label}: missing link to core repository `{url}`")

    en_h2 = H2_HEADING_RE.findall(CODE_FENCE_RE.sub("", en_text))
    zh_h2 = H2_HEADING_RE.findall(CODE_FENCE_RE.sub("", zh_text))
    if len(en_h2) != len(zh_h2):
        errors.append(
            f"profile/README.md ({len(en_h2)} H2 sections) and profile/README.zh-CN.md "
            f"({len(zh_h2)} H2 sections) have mismatched section counts"
        )

    for rel, text in (("profile/README.md", en_text), ("profile/README.zh-CN.md", zh_text)):
        for label, pattern in STALE_PROFILE_PATTERNS:
            if pattern.search(text):
                errors.append(f"{rel}: contains {label}")

    en_refs = set(FERMIX_REF_RE.findall(en_text))
    zh_refs = set(FERMIX_REF_RE.findall(zh_text))
    if en_refs != zh_refs:
        errors.append(
            "profile/README.md and profile/README.zh-CN.md disagree on `fermix#NN` references "
            f"(en={sorted(en_refs)}, zh={sorted(zh_refs)})"
        )

    for metric_label, pattern in PROFILE_METRIC_PATTERNS:
        en_values = set(pattern.findall(en_text))
        zh_values = set(pattern.findall(zh_text))
        if en_values != zh_values:
            errors.append(
                f"profile/README.md and profile/README.zh-CN.md disagree on {metric_label} "
                f"(en={sorted(en_values)}, zh={sorted(zh_values)})"
            )

    for rel in ZH_ANCHOR_FILES:
        path = root / rel
        if not path.is_file():
            errors.append(f"Missing community health file: {rel}")
            continue
        text = path.read_text(encoding="utf-8")
        has_anchor = (
            'id="简体中文"' in text
            or "id='简体中文'" in text
            or ZH_H2_RE.search(text) is not None
        )
        if not has_anchor:
            errors.append(f"{rel}: missing Simplified Chinese section anchor (`简体中文`)")

    return errors


def check_workflow_checkout_hygiene(root: Path = ROOT) -> list[str]:
    """Verify every actions/checkout step sets persist-credentials: false."""
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return []

    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        lines = yml.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines):
            match = CHECKOUT_USES_RE.match(line)
            if match is None:
                continue
            uses_indent = len(match.group(1))
            block_lines: list[str] = []
            for follow in lines[idx + 1 :]:
                stripped = follow.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                indent = len(follow) - len(follow.lstrip(" "))
                if indent < uses_indent or (indent == uses_indent and stripped.startswith("-")):
                    break
                block_lines.append(stripped)
            if not any(b == "persist-credentials: false" for b in block_lines):
                errors.append(
                    f"{rel}:{idx + 1}: actions/checkout step must set `persist-credentials: false`"
                )

    return errors


def main() -> int:
    all_errors: list[str] = []
    all_errors.extend(check_markdown_hygiene())
    all_errors.extend(check_profile_parity())
    all_errors.extend(check_workflow_checkout_hygiene())

    if all_errors:
        print("Docs & hygiene check FAILED:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        "Docs & hygiene check PASSED: Markdown links, placeholder hygiene, bilingual profile "
        "parity, and workflow checkout credentials verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
