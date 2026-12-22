"""Paths for technical artifacts in ordinary workflow cases."""
from pathlib import Path
import argparse

TECH_DIR = "_llm"
# Папки-группы внутри workflow/: дело — не сама папка, а каждая её подпапка.
# «1С» — задачи по документам, открытым из 1С (режим 1С); имя карточки — идентификаторы документа.
GROUP_DIRS = ("1С", "1C")  # кириллическая и латинская «С»
ONE_C_DIR = "1С"


def _is_service(name: str) -> bool:
    return name.startswith(("_", "."))


def iter_case_dirs(workflow: Path):
    """Case folders: top level of workflow/ plus subfolders of group folders (1С); service (_*, .*) skipped."""
    workflow = Path(workflow)
    if not workflow.is_dir():
        return
    for d in sorted(workflow.iterdir()):
        if not d.is_dir() or _is_service(d.name):
            continue
        if d.name in GROUP_DIRS:
            for sub in sorted(d.iterdir()):
                if sub.is_dir() and not _is_service(sub.name):
                    yield sub
            continue
        yield d


def case_rel_of(parts: tuple[str, ...]) -> str | None:
    """Case folder (relative to workflow/, posix) for a path given by its parts relative to workflow/."""
    if not parts or _is_service(parts[0]):
        return None
    if parts[0] in GROUP_DIRS:
        if len(parts) < 2 or _is_service(parts[1]):
            return None
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def case_for_artifact(path: Path) -> Path:
    """Return the case used for document references in a matter YAML file."""
    parent = path.parent
    return parent.parent if parent.name == TECH_DIR else parent


def technical_path(case: Path, name: str | Path, *, create_parent: bool = False) -> Path:
    """Use an existing legacy location, otherwise use _llm.

    Raise on two locations so that a reader or writer cannot silently split state.
    Anonymizer projects retain their separately enforced layout.
    """
    case = Path(case)
    name = Path(name)
    if name.is_absolute() or name.drive or ".." in name.parts or not name.parts:
        raise ValueError(f"Ожидается путь относительно служебной папки: {name}")
    legacy = case / name
    if "_anonymizer" in case.parts or case.name == TECH_DIR:
        return legacy
    current = case / TECH_DIR / name
    if legacy.exists() and current.exists():
        raise ValueError(f"Два расположения служебного файла: {legacy} и {current}")
    path = legacy if legacy.exists() else current
    if not path.resolve().is_relative_to(case.resolve()):
        raise ValueError(f"Служебный путь выходит за пределы дела: {path}")
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def case_card(case: Path) -> Path | None:
    """Existing case-context.md for reading: root of the case or _llm, None if absent.

    With two copies take the one with YAML frontmatter (the other is usually the
    stub written by the audit journal); if both or neither have it, take the root one.
    """
    case = Path(case)
    found = [p for p in (case / "case-context.md", case / TECH_DIR / "case-context.md") if p.is_file()]
    if len(found) > 1:
        for p in found:
            if p.read_text(encoding="utf-8-sig", errors="replace").lstrip().startswith("---"):
                return p
    return found[0] if found else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("name")
    args = parser.parse_args()
    try:
        print(technical_path(args.case, args.name))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
