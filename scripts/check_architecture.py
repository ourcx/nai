from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FEATURES_DIR = PROJECT_ROOT / "src/nailong_classifier/application/features"
MODS_DIR = PROJECT_ROOT / "src/nailong_classifier/application/mods"

FORBIDDEN_ASYNCIO_CALLS = {"create_task", "to_thread", "Lock"}
FORBIDDEN_DIRECT_CALLS = {"send", "update_card"}
FORBIDDEN_FEATURE_IMPORT_PARTS = {"adapters", "bot", "integrations", "persistence"}
FORBIDDEN_MOD_IMPORT_PARTS = {"adapters", "bot"}

# TODO(drift-bottle): Migrate application/features/drift_bottle.py to the Mod +
# BotRuntime architecture and remove this legacy allowlist entry.
# Capped at the existing 24 violations so new violations still fail CI/preflight.
LEGACY_FEATURE_ALLOWLIST: dict[str, int] = {
    "src/nailong_classifier/application/features/drift_bottle.py": 24,
}


@dataclass(frozen=True, order=True)
class Violation:
    path: Path
    line: int
    column: int
    message: str

    def format(self, root: Path = PROJECT_ROOT) -> str:
        try:
            path = self.path.relative_to(root)
        except ValueError:
            path = self.path
        return f"{path}:{self.line}:{self.column}: {self.message}"


def _module_is_forbidden(module: str, forbidden_parts: set[str]) -> bool:
    return bool(set(module.split(".")) & forbidden_parts)


def _relative_posix(path: Path, root: Path = PROJECT_ROOT) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


class BoundaryVisitor(ast.NodeVisitor):
    def __init__(
        self,
        path: Path,
        *,
        forbidden_import_parts: set[str] = FORBIDDEN_FEATURE_IMPORT_PARTS,
        check_direct_calls: bool = True,
        check_asyncio_calls: bool = True,
        layer_label: str = "application features",
    ) -> None:
        self.path = path
        self.forbidden_import_parts = forbidden_import_parts
        self.check_direct_calls = check_direct_calls
        self.check_asyncio_calls = check_asyncio_calls
        self.layer_label = layer_label
        self.aliases: dict[str, str] = {}
        self.violations: list[Violation] = []

    def _add(self, node: ast.AST, message: str) -> None:
        self.violations.append(
            Violation(
                self.path,
                getattr(node, "lineno", 1),
                getattr(node, "col_offset", 0) + 1,
                message,
            )
        )

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local_name = alias.asname or alias.name.split(".")[0]
            self.aliases[local_name] = alias.name
            if _module_is_forbidden(alias.name, self.forbidden_import_parts):
                self._add(node, f"forbidden import in {self.layer_label}: {alias.name}")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        for alias in node.names:
            imported = ".".join(part for part in (module, alias.name) if part)
            self.aliases[alias.asname or alias.name] = imported
            if _module_is_forbidden(imported, self.forbidden_import_parts):
                self._add(node, f"forbidden import in {self.layer_label}: {imported}")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        call_name = self._qualified_name(node.func)
        final_name = call_name.rsplit(".", 1)[-1]

        if self.check_direct_calls and final_name in FORBIDDEN_DIRECT_CALLS:
            self._add(node, f"direct call to {final_name} is forbidden")
        if (
            self.check_asyncio_calls
            and call_name.startswith("asyncio.")
            and final_name in FORBIDDEN_ASYNCIO_CALLS
        ):
            self._add(node, f"{call_name} is forbidden in {self.layer_label}")

        self.generic_visit(node)

    def _qualified_name(self, node: ast.expr) -> str:
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            parent = self._qualified_name(node.value)
            return f"{parent}.{node.attr}" if parent else node.attr
        return ""


def _scan_directory(
    directory: Path,
    *,
    forbidden_import_parts: set[str],
    check_direct_calls: bool,
    check_asyncio_calls: bool,
    layer_label: str,
    allowlist: dict[str, int] | None = None,
    strict: bool = False,
) -> list[Violation]:
    directory = Path(directory)
    if not directory.is_dir():
        return [Violation(directory, 1, 1, f"{layer_label} directory does not exist")]

    violations: list[Violation] = []
    for path in sorted(directory.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as error:
            violations.append(
                Violation(
                    path,
                    error.lineno or 1,
                    error.offset or 1,
                    f"cannot parse file: {error.msg}",
                )
            )
            continue

        visitor = BoundaryVisitor(
            path,
            forbidden_import_parts=forbidden_import_parts,
            check_direct_calls=check_direct_calls,
            check_asyncio_calls=check_asyncio_calls,
            layer_label=layer_label,
        )
        visitor.visit(tree)

        if not strict and allowlist:
            rel_path = _relative_posix(path)
            max_allowed = allowlist.get(rel_path)
            if max_allowed is not None and len(visitor.violations) <= max_allowed:
                continue

        violations.extend(visitor.violations)
    return sorted(violations)


def check_architecture(
    features_dir: Path = FEATURES_DIR,
    *,
    strict: bool = False,
) -> list[Violation]:
    return _scan_directory(
        features_dir,
        forbidden_import_parts=FORBIDDEN_FEATURE_IMPORT_PARTS,
        check_direct_calls=True,
        check_asyncio_calls=True,
        layer_label="application features",
        allowlist=LEGACY_FEATURE_ALLOWLIST,
        strict=strict,
    )


def check_mods_architecture(mods_dir: Path = MODS_DIR) -> list[Violation]:
    """Enforce that application/mods/* receive BotRuntime and never import bot or adapters."""
    return _scan_directory(
        mods_dir,
        forbidden_import_parts=FORBIDDEN_MOD_IMPORT_PARTS,
        check_direct_calls=False,
        check_asyncio_calls=False,
        layer_label="application mods",
        allowlist=None,
        strict=True,
    )


def check_all_boundaries(
    *,
    features_dir: Path = FEATURES_DIR,
    mods_dir: Path = MODS_DIR,
    strict: bool = False,
) -> list[Violation]:
    violations = check_architecture(features_dir, strict=strict)
    if Path(mods_dir).is_dir():
        violations.extend(check_mods_architecture(mods_dir))
    return sorted(violations)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify application/features and application/mods architecture boundaries."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail on legacy allowlisted violations as well (e.g. drift_bottle.py).",
    )
    args = parser.parse_args(argv)

    violations = check_all_boundaries(strict=args.strict)
    if not violations:
        suffix = " (strict mode)" if args.strict else ""
        print(f"Architecture boundaries passed{suffix}.")
        return 0

    for violation in violations:
        print(violation.format(), file=sys.stderr)
    print(
        f"Architecture boundary check failed with {len(violations)} violation(s).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
