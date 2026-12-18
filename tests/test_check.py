import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check  # noqa: E402


class CheckDocTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main_src = (REPO_ROOT / "main.typ").read_text(encoding="utf-8")

    def test_repository_baseline_passes_static_and_ast(self) -> None:
        errors = check.run_all_checks(REPO_ROOT, compile_pdf=False)
        self.assertEqual(errors, [], f"Expected clean baseline, got: {errors}")

    def test_forbids_include_and_unpinned_imports(self) -> None:
        mutated = '#include "chapter1.typ"\n' + self.main_src
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("#include" in e for e in errs), errs)

        mutated2 = '#import "@preview/cetz:0.3.1"\n' + self.main_src
        errs2 = check.check_typst_source(mutated2)
        self.assertTrue(any("unapproved or unpinned '#import'" in e for e in errs2), errs2)

    def test_forbids_external_assets_and_custom_state(self) -> None:
        mutated = self.main_src + '\n#let s = state("x", 0)\n#image("foo.png")\n#bibliography("refs.bib")\n'
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("state" in e for e in errs), errs)
        self.assertTrue(any("image" in e for e in errs), errs)
        self.assertTrue(any("bibliography" in e for e in errs), errs)

    def test_forbids_parallel_styling_and_unwrapped_wide_tables(self) -> None:
        mutated = self.main_src + (
            '\n#text(fill: rgb("#ff0000"))[bad]\n'
            "#markhl($x$)\n"
            "#set table(inset: 2pt)\n"
            "#show table.cell: set text(size: 7pt)\n"
            "===== 五级标题\n"
            "#figure(caption: [宽表], table(columns: (auto, auto, auto, auto, auto, 1fr), [a],[b],[c],[d],[e],[f])) <tab-wide-bad>\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("raw color literal" in e for e in errs), errs)
        self.assertTrue(any("raw 'markhl" in e for e in errs), errs)
        self.assertTrue(any("global '#set" in e for e in errs), errs)
        self.assertTrue(any("ad-hoc table cell font-size" in e for e in errs), errs)
        self.assertTrue(any("heading level >= 5" in e for e in errs), errs)
        self.assertTrue(any("wide table (6 columns)" in e for e in errs), errs)

    def test_enforces_label_prefixes_uniqueness_and_resolved_refs(self) -> None:
        mutated = self.main_src + (
            "\n$ x = 1 $ <badprefix-1>\n"
            "$ y = 2 $ <eq-v-def>\n"
            "参见 @eq-nonexistent-target 与 #link(<sec-missing>)[缺失节]。\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("violates semantic prefix policy" in e for e in errs), errs)
        self.assertTrue(any("duplicate label '<eq-v-def>'" in e for e in errs), errs)
        self.assertTrue(any("unresolved '@eq-nonexistent-target'" in e for e in errs), errs)
        self.assertTrue(any("unresolved link/ref target '<sec-missing>'" in e for e in errs), errs)

    def test_enforces_theorem_labels_and_proof_structure(self) -> None:
        mutated = self.main_src + (
            "\n#divider()\n"
            "#strong[定理 9.9（无标签定理）] 结论成立。\n"
            "#strong[证明]：显然成立。\n"
            "#divider()\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("must carry an inline '<thm-...>'" in e for e in errs), errs)
        self.assertTrue(any("missing QED marker" in e for e in errs), errs)
        self.assertTrue(any("must cite at least one" in e for e in errs), errs)

    def test_enforces_math_notation_invariants(self) -> None:
        mutated = self.main_src + (
            "\n$ \\frac{1}{2} + R_{t+1} + v_*(s) $\n"
            "$ G_t = R_t + gamma G_(t + 1) $\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("LaTeX macro" in e for e in errs), errs)
        self.assertTrue(any("LaTeX brace" in e for e in errs), errs)
        self.assertTrue(any("inconsistent 'v_*'" in e for e in errs), errs)
        self.assertTrue(any("violates R_(t + 1) reward indexing" in e for e in errs), errs)

    def test_enforces_impersonal_academic_chinese_prose(self) -> None:
        mutated = self.main_src + (
            "\n接下来我们看看这个颠覆性结论。\n"
            "这不是近似，而是精确恒等。\n"
            "总的来说，未来可期，顺手修了个坑。\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("first-person voice" in e for e in errs), errs)
        self.assertTrue(any("conversational signposting" in e for e in errs), errs)
        self.assertTrue(any("unquantified hype" in e for e in errs), errs)
        self.assertTrue(any("rhetorical antithesis" in e for e in errs), errs)
        self.assertTrue(any("hollow conclusion" in e for e in errs), errs)
        self.assertTrue(any("colloquial slang" in e for e in errs), errs)

    def test_repo_structure_catches_app_bloat_and_stale_readme(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.typ").write_text("// stub\n", encoding="utf-8")
            (root / "extra.typ").write_text("// bad\n", encoding="utf-8")
            (root / "package.json").write_text("{}\n", encoding="utf-8")
            (root / ".gitignore").write_text("*.pdf\n", encoding="utf-8")
            (root / "README.md").write_text("Run `./typst compile main.typ out.pdf`.\n", encoding="utf-8")
            errs = check.check_repo_structure(root)
            self.assertTrue(any("package.json" in e for e in errs), errs)
            self.assertTrue(any("extra.typ" in e for e in errs), errs)
            self.assertTrue(any("whitelist '/*'" in e for e in errs), errs)
            self.assertTrue(any("instructs running './typst'" in e for e in errs), errs)

    def test_readme_must_document_path_typst_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.typ").write_text("// stub\n", encoding="utf-8")
            (root / ".gitignore").write_text("/*\n", encoding="utf-8")
            (root / "README.md").write_text("# no build instructions\n", encoding="utf-8")
            errs = check.check_repo_structure(root)
            self.assertTrue(
                any("must document the 'typst compile main.typ' command" in e for e in errs),
                errs,
            )

    def test_enforces_ablation_derived_failure_modes(self) -> None:
        """Rules derived from recurring failure modes in the 18-replicate ablation."""
        mutated = self.main_src + (
            "\n$ 1/2 $\n"
            "#figure(caption: [表], table(columns: (auto, auto), inset: 2pt, [a], [b])) <tab-inset>\n"
            "#strong[证明]：由压缩映射定理可得唯一不动点。#h(1em) $square.filled.medium$\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertTrue(any("inline fraction" in e for e in errs), errs)
        self.assertTrue(any("duplicates compact-table styling" in e for e in errs), errs)
        self.assertTrue(any("without a stated 'gamma < 1' precondition" in e for e in errs), errs)

    def test_gamma_precondition_satisfies_contraction_rule(self) -> None:
        mutated = self.main_src + (
            "\n#strong[证明]：设 $gamma in [0, 1)$，由压缩映射定理可得唯一不动点。"
            "#h(1em) $square.filled.medium$\n"
        )
        errs = check.check_typst_source(mutated)
        self.assertFalse(
            any("without a stated 'gamma < 1' precondition" in e for e in errs), errs
        )


if __name__ == "__main__":
    unittest.main()
