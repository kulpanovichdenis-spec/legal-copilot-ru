#!/usr/bin/env python3
"""CLI медиапакета business-communication: колода, озвучка, видео, письмо.

  python tools/business_comm/media/media.py theme [--theme T]
  python tools/business_comm/media/media.py deck scaffold <content_model.yaml> --out <dir>/index.html [--theme T] [--clips media] [--intro-video] [--logo assets/logo.svg]
  python tools/business_comm/media/media.py deck check <index.html> [--decision-ref "case-context.md::<цитата>"] [--business]
  python tools/business_comm/media/media.py deck business-copy <index.html> --out <для бизнеса.html>
  python tools/business_comm/media/media.py deck export <index.html> [--pdf X.pdf] [--png slides]
  python tools/business_comm/media/media.py voice build <voiceover.yaml> --out <dir>/media [--docx <путь.docx>]
  python tools/business_comm/media/media.py voice pull <docx> --out <dir>/media
  python tools/business_comm/media/media.py voice status <dir>/media [--audio <папка клипов>]
  python tools/business_comm/media/media.py voice brief <dir>/media --deck <dir> --out <задание.md> [--files 07.mp3,08.mp3] [--internal]
  python tools/business_comm/media/media.py video plan <dir>/slides <dir>/media --out <видео.mp4> [--run]
  python tools/business_comm/media/media.py video duration <файл>
  python tools/business_comm/media/media.py mail link <UNC|https> [--check]
  python tools/business_comm/media/media.py mail preview <slides/00.png> --label "Смотреть · около 10 минут" --out <png> [--theme T]
  python tools/business_comm/media/media.py mail render <mail.yaml> --out <body.html> [--theme T] [--view <preview.png>]
  python tools/business_comm/media/media.py mail msg <body.html> --out <письмо.msg> [--preview <png>] [--template <черновик юриста.msg>] [--subject S]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import deck as D  # noqa: E402
import mail as ML  # noqa: E402
import theme as TH  # noqa: E402
import video as VD  # noqa: E402
import voice as VO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


def _out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2) if not isinstance(obj, str) else obj)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="media.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("theme")
    t.add_argument("--theme")

    dk = sub.add_parser("deck").add_subparsers(dest="sub", required=True)
    s = dk.add_parser("scaffold")
    s.add_argument("model")
    s.add_argument("--out", required=True)
    s.add_argument("--theme")
    s.add_argument("--clips")
    s.add_argument("--intro-video", action="store_true")
    s.add_argument("--logo")
    s.add_argument("--force", action="store_true")
    c = dk.add_parser("check")
    c.add_argument("deck")
    c.add_argument("--decision-ref", help="«case-context.md::<цитата>» — запись решения юриста о снятии метки черновика")
    c.add_argument("--business", action="store_true", help="проверить копию для раздачи бизнесу")
    x = dk.add_parser("export")
    x.add_argument("deck")
    x.add_argument("--pdf")
    x.add_argument("--png")
    x.add_argument("--decision-ref")
    bc = dk.add_parser("business-copy")
    bc.add_argument("deck")
    bc.add_argument("--out", required=True)

    vo = sub.add_parser("voice").add_subparsers(dest="sub", required=True)
    b = vo.add_parser("build")
    b.add_argument("spec")
    b.add_argument("--out", required=True)
    b.add_argument("--docx")
    pl = vo.add_parser("pull")
    pl.add_argument("docx")
    pl.add_argument("--out", required=True)
    st = vo.add_parser("status")
    st.add_argument("dir")
    st.add_argument("--audio")
    br = vo.add_parser("brief")
    br.add_argument("dir")
    br.add_argument("--deck", required=True)
    br.add_argument("--out", required=True)
    br.add_argument("--files")
    br.add_argument("--voice-note", default="голос, согласованный с юристом")
    br.add_argument("--internal", action="store_true",
                    help="озвучивает сам юрист или локальный инструмент без передачи наружу — consent.yaml не нужен")

    vd = sub.add_parser("video").add_subparsers(dest="sub", required=True)
    vp = vd.add_parser("plan")
    vp.add_argument("slides")
    vp.add_argument("media")
    vp.add_argument("--out", required=True)
    vp.add_argument("--intro-layout", choices=["side", "full"], default="side")
    vp.add_argument("--run", action="store_true")
    vp.add_argument("--theme")
    du = vd.add_parser("duration")
    du.add_argument("file")

    ml = sub.add_parser("mail").add_subparsers(dest="sub", required=True)
    lk = ml.add_parser("link")
    lk.add_argument("path")
    lk.add_argument("--check", action="store_true")
    pv = ml.add_parser("preview")
    pv.add_argument("slide")
    pv.add_argument("--label", required=True)
    pv.add_argument("--out", required=True)
    pv.add_argument("--theme")
    rd = ml.add_parser("render")
    rd.add_argument("spec")
    rd.add_argument("--out", required=True)
    rd.add_argument("--theme")
    rd.add_argument("--view")
    mg = ml.add_parser("msg")
    mg.add_argument("body")
    mg.add_argument("--out", required=True)
    mg.add_argument("--preview")
    mg.add_argument("--template")
    mg.add_argument("--subject")

    a = ap.parse_args(argv)
    try:
        if a.cmd == "theme":
            th = TH.load(a.theme)
            _out({"theme": th["_path"], "default": th["_is_default"], "name": th.get("name"), "status": th.get("status")})
            return 0
        if a.cmd == "deck":
            if a.sub == "scaffold":
                import bc_model as M
                out = Path(a.out)
                if out.exists() and not a.force:
                    print(f"{out} уже есть — в нём может быть ручная вёрстка; --force перезапишет", file=sys.stderr)
                    return 2
                import validate as V
                model = M.load_model(a.model)
                issues = V.validate(model)
                if V.has_errors(issues):
                    for it in issues:
                        if it.level == "error":
                            print(str(it), file=sys.stderr)
                    print("content model с ошибками валидации (в т. ч. конфиденциальность P01) — колоду не собираю; "
                          "сначала comm.py validate без ошибок", file=sys.stderr)
                    return 1
                th = TH.load(a.theme)
                out.parent.mkdir(parents=True, exist_ok=True)
                logo = a.logo
                if not logo and th.get("_logo_path") and Path(th["_logo_path"]).exists():
                    import shutil
                    src = Path(th["_logo_path"])
                    (out.parent / "assets").mkdir(exist_ok=True)
                    shutil.copy2(src, out.parent / "assets" / src.name)
                    logo = f"assets/{src.name}"
                out.write_text(D.scaffold(model, th, a.clips, a.intro_video, logo), encoding="utf-8")
                _out({"deck": str(out), "theme": th["_path"], "default_theme": th["_is_default"]})
                return 0
            if a.sub == "check":
                issues = D.check(a.deck, a.decision_ref, a.business)
                for lvl, code, msg in issues:
                    print(f"{lvl.upper():5} {code} {msg}")
                errors = sum(1 for i in issues if i[0] == "error")
                print(f"Итог: ошибок {errors}, предупреждений {len(issues) - errors}")
                return 1 if errors else 0
            if a.sub == "business-copy":
                out = D.business_copy(a.deck, a.out)
                bad = [i for i in D.check(out, decision_ref="-", business=True) if i[1] in ("D02", "D05", "D07", "D08")]
                for lvl, code, msg in bad:
                    print(f"{lvl.upper():5} {code} {msg}")
                _out({"business_copy": str(out), "errors": len(bad)})
                return 1 if bad else 0
            if a.sub == "export":
                errs = [i for i in D.check(a.deck, a.decision_ref) if i[0] == "error"]
                if errs:
                    for _, code, msg in errs:
                        print(f"ERROR {code} {msg}", file=sys.stderr)
                    print("экспорт остановлен: сначала исправить колоду (deck check)", file=sys.stderr)
                    return 1
                deck = Path(a.deck)
                pdf = Path(a.pdf) if a.pdf else deck.with_suffix(".pdf")
                D.export_pdf(deck, pdf)
                res = {"pdf": str(pdf)}
                if a.png:
                    res["png"] = len(D.export_png(pdf, a.png))
                _out(res)
                return 0
        if a.cmd == "voice":
            if a.sub == "build":
                _out(VO.build(a.spec, a.out, a.docx))
            elif a.sub == "pull":
                _out(VO.pull(a.docx, a.out))
            elif a.sub == "status":
                rep = VO.status(a.dir, a.audio)
                _out(rep)
                return 1 if rep["stale"] or rep["missing"] else 0
            elif a.sub == "brief":
                if a.files:
                    files = [f.strip() for f in a.files.split(",") if f.strip()]
                else:
                    rep = VO.status(a.dir)
                    files = rep["stale"] + rep["missing"] + rep["unknown"]
                if not a.internal:
                    ok, why = VO.consent_ok(a.dir)
                    if not ok:
                        print(f"ERROR {why}", file=sys.stderr)
                        return 1
                _out({"brief": str(VO.brief(a.dir, files, a.deck, a.out, a.voice_note)), "clips": files})
            return 0
        if a.cmd == "video":
            if a.sub == "plan":
                th = TH.load(a.theme)
                cmds = VD.plan(a.slides, a.media, a.out, a.intro_layout, bg=th.get("video_bg") or th["colors"]["ink"])
                if a.run:
                    VD.run(cmds)
                    sec = VD.duration(a.out)
                    _out({"video": a.out, "duration": VD.human(sec) if sec else None})
                else:
                    for cmd in cmds:
                        print(" ".join(f'"{p}"' if " " in p else p for p in cmd))
                return 0
            sec = VD.duration(a.file)
            if sec is None:
                print("длительность не определена", file=sys.stderr)
                return 1
            _out({"seconds": round(sec, 1), "human": VD.human(sec), "about": VD.about(sec)})
            return 0
        if a.cmd == "mail":
            if a.sub == "link":
                url = ML.link(a.path)
                res = {"url": url}
                if a.check:
                    allowed = set(TH.load(None).get("corporate_hosts") or [])
                    if not a.path.strip().lower().startswith("http"):
                        allowed.add(ML.host(url))  # хост из корпоративного UNC-пути юриста
                    res["check"] = ML.check_link(url, allowed)
                _out(res)
                return 0
            if a.sub == "preview":
                _out({"preview": str(ML.preview(a.slide, a.label, TH.load(a.theme), a.out))})
                return 0
            if a.sub == "render":
                frag = ML.render(ML.load_spec(a.spec), TH.load(a.theme))
                errs = ML.inspect(frag)
                for er in errs:
                    print(f"ERROR {er}", file=sys.stderr)
                if errs:
                    return 1
                Path(a.out).write_text(frag, encoding="utf-8")
                res = {"body": a.out}
                if a.view:
                    view = Path(a.out).with_name("_просмотр.html")
                    view.write_text(ML.preview_html(frag, a.view), encoding="utf-8")
                    res["view"] = str(view)
                _out(res)
                return 0
            if a.sub == "msg":
                _out(ML.msg(a.body, a.out, a.preview, a.template, a.subject))
                return 0
    except (ValueError, RuntimeError, FileNotFoundError, TH.ThemeError) as ex:
        print(f"ERROR {ex}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
