#!/usr/bin/env python3
"""Executable architecture, design-system, notation, prose, and AST checks for bellman-notes."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ALLOWED_IMPORTS = {
    '#import "@preview/fletcher:0.5.8" as fletcher: diagram, node, edge',
    '#import "@preview/mannot:0.3.0": markhl',
}
ALLOWED_LABEL_PREFIXES = (
    "sec-",
    "eq-",
    "fig-",
    "tab-",
    "def-",
    "prop-",
    "lem-",
    "thm-",
    "fact-",
)
REQUIRED_PREAMBLE_DEFS = ("eqbox", "mhl", "mhlb", "mhlg", "compact-table", "divider")
REQUIRED_FONTS = (
    "New Computer Modern",
    "Source Han Serif SC",
    "Noto Serif CJK SC",
    "Source Han Sans SC",
    "Noto Sans CJK SC",
    "Liberation Sans",
)
FORBIDDEN_REPO_ARTIFACTS = (
    "package.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lockb",
    "Cargo.toml",
    "pyproject.toml",
    "go.mod",
    "src",
)

PROSE_BANS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("first-person voice", re.compile(r"我们|笔者|作者本人|(?<![“\"'a-zA-Z])我(?![”\"'们])")),
    (
        "conversational signposting",
        re.compile(r"接下来我们|更有意思的是|具体有下面这|说句实话|说实话|不难发现|显而易见的是|众所周知"),
    ),
    (
        "rhetorical antithesis cliché",
        re.compile(r"不是[^，。；\n]{1,35}[，,]?\s*而是|既不是[^，。；\n]{1,35}[，,]?\s*也不是|这两件事同时成立"),
    ),
    ("hollow conclusion", re.compile(r"总的来说[，,]|总而言之[，,]|未来可期|拭目以待")),
    ("colloquial slang", re.compile(r"套一层壳|顺手修了个坑|吃掉不少位置|真东西|踩坑|避坑指南")),
    ("unquantified hype", re.compile(r"颠覆性|史诗级|极其恐怖|完美解决|令人哭笑不得|暗藏玄机")),
)

LATEX_LEAK_RE = re.compile(
    r"\\(mathbb|sum|frac|mid|cdot|rightarrow|leftarrow|infty|alpha|beta|gamma|theta|pi|nabla|partial|text|mathbf|mathcal)\b"
)
BRACE_SUBSUP_RE = re.compile(r"\b[A-Za-z]_\{[^}]+\}|\b[A-Za-z]\^\{[^}]+\}")

# Failure modes observed across 18 ablation replicates. Each is a mechanical
# rule, so it belongs in the linter rather than in prose instructions.
INLINE_FRACTION_RE = re.compile(r"(?<![\w.])(\d+)\s*/\s*(\d+)(?![\w.])")
TABLE_INSET_RE = re.compile(r"\btable\s*\(.*\binset\s*:")
CONTRACTION_CLAIM_RE = re.compile(r"(压缩映射|contraction|不动点唯一|unique fixed point)")
DISCOUNT_GUARD_RE = re.compile(r"gamma\s*(<|lt)\s*1|gamma\s*in\s*\[0,\s*1\)|gamma\s*in\s*\(0,\s*1\)")


def _strip_line_comment(line: str) -> str:
    idx = line.find("//")
    if idx == -1:
        return line
    # Avoid stripping URLs like https://
    if idx > 0 and line[idx - 1] == ":":
        return line
    return line[:idx]


def check_repo_structure(repo_root: Path) -> list[str]:
    errors: list[str] = []
    main_typ = repo_root / "main.typ"
    if not main_typ.is_file():
        errors.append("Missing authoritative source file: main.typ")

    for name in FORBIDDEN_REPO_ARTIFACTS:
        if (repo_root / name).exists():
            errors.append(f"Forbidden application-framework artifact in document repo: {name}")

    # Check no local .typ modules outside .tmp
    extra_typ = [
        p.relative_to(repo_root).as_posix()
        for p in repo_root.rglob("*.typ")
        if ".tmp" not in p.parts and ".git" not in p.parts and p != main_typ
    ]
    if extra_typ:
        errors.append(f"Unexpected extra .typ files (single-file architecture violated): {extra_typ}")

    gitignore = repo_root / ".gitignore"
    if gitignore.is_file():
        gi_lines = [l.strip() for l in gitignore.read_text(encoding="utf-8").splitlines() if l.strip() and not l.strip().startswith("#")]
        if not gi_lines or gi_lines[0] != "/*":
            errors.append(".gitignore must start with root whitelist '/*'")
    else:
        errors.append("Missing .gitignore")

    readme = repo_root / "README.md"
    if readme.is_file():
        readme_text = readme.read_text(encoding="utf-8")
        # A vendored `./typst` binary is never tracked (.gitignore whitelists
        # only text sources), so a README that tells readers to run it is
        # unsatisfiable in a clean checkout. Require PATH `typst` instead.
        if re.search(r"`\./typst\b", readme_text):
            errors.append(
                "README.md instructs running './typst'; that binary is never tracked. "
                "Document the PATH 'typst' command instead."
            )
        if "typst compile main.typ" not in readme_text:
            errors.append("README.md must document the 'typst compile main.typ' command")

    return errors


def check_typst_source(src: str) -> list[str]:
    errors: list[str] = []
    raw_lines = src.splitlines()
    code_lines = [_strip_line_comment(l) for l in raw_lines]

    # Locate first chapter heading (`= ...`) to separate preamble/frontmatter from chapters
    first_h1_idx = next(
        (i for i, l in enumerate(code_lines) if re.match(r"^=\s+\S", l)),
        len(code_lines),
    )
    # Locate end of style preamble (`//  封面标题与目录` or first `#align(center)` / `#figure(`)
    style_end_idx = next(
        (i for i, l in enumerate(code_lines) if re.match(r"^#(align\(center\)|figure\()", l.strip())),
        first_h1_idx,
    )

    # 1. Imports / includes / external IO / custom state
    imports_found: set[str] = set()
    for idx, line in enumerate(code_lines, 1):
        stripped = line.strip()
        if re.match(r"^#include\b", stripped):
            errors.append(f"L{idx}: '#include' is forbidden; main.typ must remain self-contained")
        if re.match(r"^#import\b", stripped):
            imports_found.add(stripped)
            if stripped not in ALLOWED_IMPORTS:
                errors.append(f"L{idx}: unapproved or unpinned '#import': {stripped}")
        if re.search(r"(?<![a-zA-Z0-9_-])#?state\s*\(", line):
            errors.append(f"L{idx}: custom '#state(...)' is forbidden; use built-in counters/context/query")
        if re.search(r"(?<![a-zA-Z0-9_.-])(csv|json|yaml|xml|toml|bibliography|read)\s*\(", line):
            errors.append(f"L{idx}: external data/bibliography loading is forbidden")
        # External image("...") loading (distinct from `kind: image` in `#show figure.where(kind: image)`)
        if re.search(r"(?<![a-zA-Z0-9_.-])image\s*\(", line):
            errors.append(f"L{idx}: external 'image(...)' file loading is forbidden; use inline Fletcher diagrams")

    missing_imports = ALLOWED_IMPORTS - imports_found
    if missing_imports:
        errors.append(f"Missing required pinned imports: {sorted(missing_imports)}")

    # 2. Preamble required macros & font fallback stack
    preamble_text = "\n".join(code_lines[:style_end_idx])
    for macro in REQUIRED_PREAMBLE_DEFS:
        if not re.search(rf"#let\s+{re.escape(macro)}\b", preamble_text):
            errors.append(f"Preamble missing required design-system helper '#let {macro}'")
    for font in REQUIRED_FONTS:
        if f'"{font}"' not in preamble_text:
            errors.append(f"Preamble font fallback stack missing required CI/local font '{font}'")
    if "counter(math.equation).update(0)" not in preamble_text:
        errors.append("Preamble must reset equation counter on level-1 headings")

    # 3. No parallel styling in body after style preamble
    for idx in range(style_end_idx, len(code_lines)):
        line = code_lines[idx]
        ln = idx + 1
        if re.search(r"\b(rgb|cmyk|oklab|oklch|color\.hsl|color\.hsv)\s*\(", line):
            errors.append(f"L{ln}: raw color literal in body; reuse preamble palette constants")
        if re.search(r"\bmarkhl\s*\(", line):
            errors.append(f"L{ln}: raw 'markhl(...)' in body; use mhl/mhlb/mhlg macros")
        if re.search(r"#set\s+(page|heading|table)\s*\(", line):
            errors.append(f"L{ln}: global '#set page/heading/table' override in body is forbidden")
        if re.search(r"show\s+table\.cell[^:\n]*:\s*set\s+text\s*\(\s*size:", line):
            errors.append(f"L{ln}: ad-hoc table cell font-size override; wrap dense tables in compact-table(...)")
        if re.match(r"^={5,}\s+", line):
            errors.append(f"L{ln}: heading level >= 5 is forbidden (maximum depth is 4)")

    # Wide tables (>= 6 columns) must use compact-table(...)
    code_joined = "\n".join(code_lines)
    for m in re.finditer(r"(compact-table\s*\(\s*)?table\s*\(\s*columns:\s*\(([^)]+)\)", code_joined):
        is_compact = bool(m.group(1))
        cols = [c.strip() for c in m.group(2).split(",") if c.strip()]
        if len(cols) >= 6 and not is_compact:
            ln = code_joined[: m.start()].count("\n") + 1
            errors.append(f"L{ln}: wide table ({len(cols)} columns) must be wrapped in compact-table(...)")

    # 4. Semantic labels & cross-references
    # Mask out #link(<...>), #ref(<...>), and string literals like "<->" before extracting label definitions
    masked = re.sub(r'"(?:[^"\\]|\\.)*"', '""', code_joined)
    link_targets = [
        (masked[: m.start()].count("\n") + 1, m.group(1))
        for m in re.finditer(r"#(?:link|ref)\s*\(\s*<([a-zA-Z0-9_.:-]+)>\s*\)", masked)
    ]
    masked_no_links = re.sub(r"#(?:link|ref)\s*\(\s*<[a-zA-Z0-9_.:-]+>\s*\)", "", masked)

    defined_labels: dict[str, int] = {}
    for m in re.finditer(r"<([a-zA-Z][a-zA-Z0-9_.:-]*)>", masked_no_links):
        lbl = m.group(1)
        ln = masked_no_links[: m.start()].count("\n") + 1
        if not lbl.startswith(ALLOWED_LABEL_PREFIXES):
            errors.append(
                f"L{ln}: label '<{lbl}>' violates semantic prefix policy {ALLOWED_LABEL_PREFIXES}"
            )
        if lbl in defined_labels:
            errors.append(f"L{ln}: duplicate label '<{lbl}>' (first defined at L{defined_labels[lbl]})")
        else:
            defined_labels[lbl] = ln

    for ln, target in link_targets:
        if target not in defined_labels:
            errors.append(f"L{ln}: unresolved link/ref target '<{target}>'")

    for m in re.finditer(r"(?<![a-zA-Z0-9_@])@([a-zA-Z][a-zA-Z0-9_.:-]*)", masked):
        ref_name = m.group(1).rstrip(".,;:")
        ln = masked[: m.start()].count("\n") + 1
        if ref_name not in defined_labels:
            errors.append(f"L{ln}: unresolved '@{ref_name}' cross-reference")

    # 5. Formal blocks (定义 / 命题 / 引理 / 定理) & Proof blocks
    kind_to_prefix = {"定义": "def-", "命题": "prop-", "引理": "lem-", "定理": "thm-"}
    for idx, line in enumerate(code_lines, 1):
        m = re.search(r"#strong\[(定义|命题|引理|定理)\s*[0-9]", line)
        if m:
            kind = m.group(1)
            expected_prefix = kind_to_prefix[kind]
            if not re.search(rf"<{re.escape(expected_prefix)}[a-zA-Z0-9_.-]+>", line):
                errors.append(
                    f"L{idx}: '#strong[{kind} ...]' must carry an inline '<{expected_prefix}...>' label"
                )

    proof_starts = [i for i, l in enumerate(code_lines) if "#strong[证明]" in l]
    for p_idx in proof_starts:
        # Find end of proof section (next divider, heading, or another formal theorem/proof block)
        end_idx = len(code_lines)
        for j in range(p_idx + 1, len(code_lines)):
            l_strip = code_lines[j].strip()
            if (
                l_strip.startswith("#divider()")
                or re.match(r"^={1,4}\s+", l_strip)
                or re.search(r"#strong\[(定义|命题|引理|定理|证明)", l_strip)
            ):
                end_idx = j
                break
        proof_block = "\n".join(code_lines[p_idx:end_idx])
        ln = p_idx + 1
        if "square.filled.medium" not in proof_block:
            errors.append(f"L{ln}: proof block missing QED marker 'square.filled.medium'")
        has_citation = bool(
            re.search(
                r"#link\(<[a-zA-Z0-9_.-]+>\)|#ref\(<[a-zA-Z0-9_.-]+>\)|@[a-zA-Z][a-zA-Z0-9_.-]*|\bP(?:1[0-4]|[1-9])\b|(?:定理|引理|命题|定义|公理|不等式|归一性)",
                proof_block,
            )
        )
        if not has_citation:
            errors.append(f"L{ln}: proof block must cite at least one definition, property (P1-P14), lemma, or equation")

    # 6. Mathematical notation & academic Chinese prose rules
    for idx, line in enumerate(code_lines, 1):
        m_latex = LATEX_LEAK_RE.search(line)
        if m_latex:
            errors.append(f"L{idx}: LaTeX macro '{m_latex.group(0)}' in Typst source")
        m_brace = BRACE_SUBSUP_RE.search(line)
        if m_brace:
            errors.append(f"L{idx}: LaTeX brace subscript/superscript '{m_brace.group(0)}'; use Typst '(...)'")

        # Body chapters (from first `= ` onward): enforce v_star/q_star/pi_star over v_*/q_*/pi_*
        if idx - 1 >= first_h1_idx:
            m_star = re.search(r"\b(v|q|pi)_\*", line)
            if m_star:
                errors.append(
                    f"L{idx}: inconsistent '{m_star.group(0)}' in body; use '{m_star.group(1)}_star'"
                )

        # Reward convention guard: flag `R_t + gamma` unless line or immediate block explicitly contrasts conventions
        if re.search(r"\bR_t\s*\+\s*gamma\b", line):
            window = "\n".join(code_lines[max(0, idx - 4) : min(len(code_lines), idx + 3)])
            if "约定" not in window and "R_(t + 1)" not in window:
                errors.append(
                    f"L{idx}: 'R_t + gamma' violates R_(t + 1) reward indexing convention without explicit contrast note"
                )

        for rule_name, pattern in PROSE_BANS:
            m_prose = pattern.search(line)
            if m_prose:
                errors.append(f"L{idx}: forbidden {rule_name}: '{m_prose.group(0)}'")

        # Recurring ablation failure mode: writing a bare `$1/2$` display
        # instead of Typst `frac(1, 2)`. Only checked inside math, and only
        # where the operands are plain digits.
        if "$" in line:
            for math_seg in re.findall(r"\$[^$]*\$", line):
                m_frac = INLINE_FRACTION_RE.search(math_seg)
                if m_frac:
                    errors.append(
                        f"L{idx}: inline fraction '{m_frac.group(0)}' in math; use Typst 'frac({m_frac.group(1)}, {m_frac.group(2)})'"
                    )
                    break

        # Recurring ablation failure mode: reintroducing a local `inset:` on a
        # table, which duplicates what compact-table(...) already sets. The
        # preamble owns the single legitimate `set table(inset: ...)`.
        if idx - 1 >= style_end_idx and TABLE_INSET_RE.search(line):
            errors.append(
                f"L{idx}: local 'inset:' on table(...) duplicates compact-table styling; remove it"
            )

        # Recurring ablation failure mode: asserting a contraction / unique
        # fixed point without stating the gamma < 1 precondition. Scoped to
        # proof blocks only, since prose, headings, and table cells legitimately
        # mention the term without a guard. A proof block is the span between a
        # `#strong[证明]` marker and the next divider or heading.
        if CONTRACTION_CLAIM_RE.search(line) and not DISCOUNT_GUARD_RE.search(line):
            proof_start = None
            stmt_start = None
            for j in range(idx - 1, max(-1, idx - 41), -1):
                stripped = code_lines[j].strip()
                if stripped.startswith("#divider()") or re.match(r"^={1,4}\s+", stripped):
                    break
                if "#strong[证明]" in code_lines[j] and proof_start is None:
                    proof_start = j
                if re.search(r"#strong\[(命题|定理|引理|定义)", code_lines[j]) and stmt_start is None:
                    stmt_start = j
                    break
            # The precondition may be stated by the theorem being proved, not
            # only inside the proof body, so include the enclosing statement.
            scope_start = stmt_start if stmt_start is not None else proof_start
            if proof_start is not None and scope_start is not None:
                window = "\n".join(code_lines[scope_start:idx])
                if not DISCOUNT_GUARD_RE.search(window):
                    errors.append(
                        f"L{idx}: contraction/fixed-point claim in a proof without a stated 'gamma < 1' precondition"
                    )

    return errors


def check_typst_compiler(main_typ: Path, compile_pdf: bool = True, pdf_out: Path | None = None) -> list[str]:
    errors: list[str] = []
    typst_bin = shutil.which("typst")
    if not typst_bin:
        return ["'typst' compiler executable not found on PATH"]

    ver_proc = subprocess.run([typst_bin, "--version"], capture_output=True, text=True, check=False)
    m_ver = re.search(r"typst\s+(\d+)\.(\d+)", ver_proc.stdout)
    if not m_ver or (int(m_ver.group(1)), int(m_ver.group(2))) < (0, 15):
        errors.append(f"Typst >= 0.15 required; got: {ver_proc.stdout.strip()}")
        return errors

    eval_expr = """(
      headings: query(heading).map(h => (
        level: h.level,
        page: h.location().page(),
        label: if h.has("label") { str(h.label) } else { none },
        numbered: if h.numbering == none {
          false
        } else if type(h.numbering) == function {
          (h.numbering)(..range(h.level).map(_ => 1)) != none
        } else {
          true
        },
      )),
      figures: query(figure).map(f => (
        kind: repr(f.kind),
        page: f.location().page(),
        label: if f.has("label") { str(f.label) } else { none },
        has_cap: f.caption != none,
        supp: repr(f.supplement),
      )),
      tables_total: query(table).len(),
      tables_in_fig: query(figure.where(kind: table)).len(),
    )"""

    eval_proc = subprocess.run(
        [typst_bin, "eval", "--in", str(main_typ), eval_expr],
        capture_output=True,
        text=True,
        cwd=str(main_typ.parent),
        check=False,
    )
    if eval_proc.returncode != 0:
        errors.append(f"typst eval failed:\n{eval_proc.stderr.strip()}")
        return errors

    ast = json.loads(eval_proc.stdout)
    headings = ast["headings"]
    h1_count = sum(1 for h in headings if h["level"] == 1)
    if h1_count < 8:
        errors.append(f"Expected at least 8 level-1 chapters; found {h1_count}")

    for h in headings:
        lvl = h["level"]
        if lvl <= 2 and not h["numbered"]:
            errors.append(f"Page {h['page']}: level-{lvl} heading must be numbered")
        if lvl >= 3 and h["numbered"]:
            errors.append(f"Page {h['page']}: level-{lvl} heading must remain unnumbered")
        if lvl <= 2 and (not h["label"] or not h["label"].startswith("sec-")):
            errors.append(f"Page {h['page']}: level-{lvl} heading missing '<sec-...>' label (got {h['label']})")

    if ast["tables_total"] != ast["tables_in_fig"]:
        errors.append(
            f"All tables must be wrapped in #figure(...): found {ast['tables_total']} tables vs {ast['tables_in_fig']} table figures"
        )

    for fig in ast["figures"]:
        lbl = fig["label"]
        kind = fig["kind"]
        if not fig["has_cap"]:
            errors.append(f"Page {fig['page']}: figure ({kind}, label={lbl}) is missing caption")
        if not lbl:
            errors.append(f"Page {fig['page']}: figure ({kind}) is missing semantic label")
        elif kind == "table":
            if not lbl.startswith("tab-"):
                errors.append(f"Page {fig['page']}: table figure must use '<tab-...>' label (got '<{lbl}>')")
            if "表" not in fig["supp"]:
                errors.append(f"Page {fig['page']}: table figure supplement must be [表] (got {fig['supp']})")
        else:
            if not lbl.startswith("fig-"):
                errors.append(f"Page {fig['page']}: diagram figure must use '<fig-...>' label (got '<{lbl}>')")
            if "图" not in fig["supp"]:
                errors.append(f"Page {fig['page']}: diagram figure supplement must be [图] (got {fig['supp']})")

    if compile_pdf:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = pdf_out if pdf_out is not None else Path(tmpdir) / "bellman-notes.pdf"
            comp_proc = subprocess.run(
                [typst_bin, "compile", str(main_typ), str(out_path)],
                capture_output=True,
                text=True,
                cwd=str(main_typ.parent),
                check=False,
            )
            if comp_proc.returncode != 0:
                errors.append(f"typst compile failed:\n{comp_proc.stderr.strip()}")
            elif not out_path.is_file() or out_path.stat().st_size < 1024:
                errors.append("Compiled PDF is missing or unexpectedly empty")
            else:
                with out_path.open("rb") as fh:
                    if fh.read(5) != b"%PDF-":
                        errors.append("Compiled output does not start with valid '%PDF-' magic header")

    return errors


def run_all_checks(repo_root: Path, compile_pdf: bool = True, pdf_out: Path | None = None) -> list[str]:
    errors = check_repo_structure(repo_root)
    main_typ = repo_root / "main.typ"
    if main_typ.is_file():
        src = main_typ.read_text(encoding="utf-8")
        errors.extend(check_typst_source(src))
        if not errors:
            errors.extend(check_typst_compiler(main_typ, compile_pdf=compile_pdf, pdf_out=pdf_out))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate bellman-notes source, conventions, and Typst AST/PDF build.")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1], help="Repository root path")
    parser.add_argument("--skip-pdf", action="store_true", help="Run static + Typst AST eval checks without writing PDF")
    parser.add_argument("--pdf-out", type=Path, default=None, help="Optional output path for compiled PDF")
    args = parser.parse_args(argv)

    repo_root = args.repo.resolve()
    errors = run_all_checks(repo_root, compile_pdf=not args.skip_pdf, pdf_out=args.pdf_out)
    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        print(f"\nCheck failed with {len(errors)} error(s).", file=sys.stderr)
        return 1

    mode = "static + AST" if args.skip_pdf else "static + AST + PDF build"
    print(f"[OK] All checks passed ({mode}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
