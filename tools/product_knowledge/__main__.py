"""CLI слоя продуктов: python -m tools.product_knowledge [--root PATH] <navigator|claims> …"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

from . import claims, navigator  # noqa: E402
from .paths import ProductKnowledgeError, check_slug, default_root, guard  # noqa: E402


def _out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m tools.product_knowledge")
    ap.add_argument("--root", type=Path, default=None)
    top = ap.add_subparsers(dest="area", required=True)
    nav = top.add_parser("navigator").add_subparsers(dest="cmd", required=True)
    p = nav.add_parser("build"); p.add_argument("--product")
    cl = top.add_parser("claims").add_subparsers(dest="cmd", required=True)
    p = cl.add_parser("add")
    p.add_argument("--case", required=True); p.add_argument("--creative", required=True)
    p.add_argument("--from", dest="src", required=True, type=Path)
    p = cl.add_parser("approve-creative")
    p.add_argument("--case", required=True); p.add_argument("--creative", required=True); p.add_argument("--by", required=True)
    p = cl.add_parser("confirm")
    p.add_argument("ids", nargs="+"); p.add_argument("--by", required=True)
    p.add_argument("--accepted-by"); p.add_argument("--accepted-at")
    p.add_argument("--override-conflict", action="store_true",
                   help="только по прямому слову юриста в сессии")
    p = cl.add_parser("discard"); p.add_argument("--case", required=True); p.add_argument("ids", nargs="*")
    p.add_argument("--by", required=True)
    p = cl.add_parser("deactivate")
    p.add_argument("id"); p.add_argument("--reason", required=True); p.add_argument("--by", required=True)
    p = cl.add_parser("find")
    p.add_argument("--product", required=True); p.add_argument("--form"); p.add_argument("--channel")
    p.add_argument("--jurisdiction", default="RU")
    p = cl.add_parser("pending"); p.add_argument("--product"); p.add_argument("--case")
    return ap


def run(args) -> object:
    root = guard(args.root or default_root())
    if getattr(args, "product", None) is not None:
        args.product = check_slug(args.product)
    if args.area == "navigator":
        if args.product:
            navigator.build_for(root, {args.product})
            return [args.product]
        return navigator.build_all(root)
    if args.cmd == "add":
        try:
            items = json.loads(guard(args.src).read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise ProductKnowledgeError(f"--from: не JSON ({exc})") from None
        if not isinstance(items, list) or not all(isinstance(it, dict) for it in items):
            raise ProductKnowledgeError("--from: нужен JSON-список объектов")
        return claims.add(root, args.case, args.creative, items)
    if args.cmd == "approve-creative":
        claims.approve_creative(root, args.case, args.creative, by=args.by)
        return {"approved": [args.case, args.creative]}
    if args.cmd == "confirm":
        fields = {k: v for k, v in (("accepted_by", args.accepted_by), ("accepted_at", args.accepted_at)) if v}
        warnings = claims.confirm(root, args.ids, by=args.by, fields=fields or None,
                                  override_conflict=args.override_conflict)
        return {"confirmed": args.ids, "warnings": warnings}
    if args.cmd == "discard":
        return claims.discard(root, args.case, args.ids or None, by=args.by)
    if args.cmd == "deactivate":
        claims.deactivate(root, args.id, reason=args.reason, by=args.by)
        return {"deactivated": args.id}
    if args.cmd == "find":
        return claims.find(root, args.product, form=args.form, channel=args.channel,
                           jurisdiction=args.jurisdiction)
    return claims.pending(root, product=args.product, case=args.case)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        _out(run(args))
    except (ProductKnowledgeError, OSError, KeyError) as exc:
        print(f"Отказ: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
