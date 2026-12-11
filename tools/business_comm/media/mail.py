#!/usr/bin/env python3
"""Сопроводительное письмо бизнесу: HTML для Outlook, превью с кнопкой ▶, ссылка, .msg.

Вёрстка — таблицы и inline-стили (Outlook рисует письмо движком Word). Картинка-превью
вкладывается в письмо и подключается как cid:preview. Письмо только сохраняется как .msg:
отправляет юрист сам.
"""
from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, urlparse

import yaml

import theme as TH

FINAL_RE = re.compile(r"(финальн|готов[аоы]?\s+к\s+(показу|отправке|подаче|рассылке))", re.IGNORECASE)
MARKER_RE = re.compile(r"\[(ПРОВЕРИТЬ|СВЕРИТЬ|УКАЗАТЬ|ВОПРОС БИЗНЕСУ|СТРАТЕГИЧЕСКОЕ)[^\]]*\]")


def e(text) -> str:
    return html.escape(str(text or ""), quote=True)


def _inline(text) -> str:
    """Экранирование + **жирный** из спецификации."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", e(text))


def load_spec(path: str | Path) -> dict:
    spec = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    for k in ("subject", "greeting", "paragraphs", "cta"):
        if not spec.get(k):
            raise ValueError(f"mail.yaml: нет поля {k}")
    if not str(spec["cta"].get("url", "")).startswith("https://"):
        raise ValueError("mail.yaml: cta.url должен быть https-ссылкой (UNC-путь перевести командой mail link)")
    return spec


def render(spec: dict, theme: dict) -> str:
    c = theme["colors"]
    font = f"font-family:{theme['font_stack']};"
    W = int(theme["email"]["width"])
    inner = W - 74
    radius = int(theme["email"]["button_radius"])
    url = e(spec["cta"]["url"])

    def p(txt, pad="0 0 14px 0", size=14, color=None):
        return (f'<tr><td style="padding:{pad};{font}font-size:{size}px;line-height:{round(size * 1.45)}px;'
                f'color:{color or c["primary"]};">{_inline(txt)}</td></tr>')

    def line(h):
        cells = "".join(f'<td height="{h}" bgcolor="{col}" style="height:{h}px;line-height:{h}px;font-size:0;'
                        f'background-color:{col};">&nbsp;</td>' for col in TH.gradient_steps(theme))
        return (f'<table role="presentation" width="{inner}" cellpadding="0" cellspacing="0" border="0" '
                f'style="width:{inner}px;border-collapse:collapse;"><tr>{cells}</tr></table>')

    rows = [p(f"**{spec['greeting']}**")]
    pars = spec["paragraphs"]
    rows += [p(t, "0 0 20px 0" if k == len(pars) - 1 else "0 0 14px 0") for k, t in enumerate(pars)]
    if spec.get("preview", True):
        rows.append(f'<tr><td style="padding:0 0 16px 0;"><a href="{url}" target="_blank" style="text-decoration:none;">'
                    f'<img src="cid:preview" width="{inner}" alt="{e(spec["cta"].get("alt", spec["cta"].get("label", "")))}" '
                    f'style="display:block;width:{inner}px;max-width:{inner}px;border:0;outline:none;"></a></td></tr>')
    note = spec["cta"].get("note")
    rows.append(
        f'<tr><td style="padding:0 0 26px 0;"><table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;"><tr><td bgcolor="{c["primary"]}" style="background-color:{c["primary"]};'
        f'border-radius:{radius}px;padding:11px 30px;"><a href="{url}" target="_blank" style="{font}font-size:15px;'
        f'line-height:18px;font-weight:bold;color:#ffffff;text-decoration:none;">&#9654;&nbsp; {e(spec["cta"].get("label", "Открыть"))}</a></td>'
        + (f'<td style="padding-left:16px;{font}font-size:13px;line-height:18px;color:{c["muted"]};">{e(note)}</td>' if note else "")
        + '</tr></table></td></tr>')
    tk = spec.get("takeaways")
    if tk and tk.get("items"):
        rows.append(f'<tr><td style="padding:0 0 18px 0;font-size:0;line-height:0;">{line(3)}</td></tr>')
        if tk.get("title"):
            rows.append(p(f"**{tk['title']}**", "0 0 12px 0", 15))
        items = tk["items"][:4]
        cw = (inner - 4 * (len(items) - 1)) // len(items)
        cells = []
        for k, it in enumerate(items, start=1):
            cells.append(
                f'<td width="{cw}" valign="top" bgcolor="{c["bg"]}" style="width:{cw}px;padding:12px 10px;'
                f'background-color:{c["bg"]};{font}"><div style="{font}font-size:20px;line-height:22px;font-weight:bold;'
                f'color:{c["accent"]};">{k}</div><div style="{font}font-size:13px;line-height:17px;font-weight:bold;'
                f'color:{c["primary"]};padding-top:4px;">{e(it.get("title"))}</div>'
                + (f'<div style="{font}font-size:12px;line-height:16px;color:{c["muted"]};padding-top:3px;">{e(it.get("sub"))}</div>' if it.get("sub") else "")
                + "</td>")
        gap = '<td width="4" style="width:4px;font-size:0;">&nbsp;</td>'
        rows.append(f'<tr><td style="padding:0 0 22px 0;"><table role="presentation" width="{inner}" cellpadding="0" '
                    f'cellspacing="0" border="0" style="width:{inner}px;border-collapse:collapse;"><tr>{gap.join(cells)}</tr></table></td></tr>')
    rows += [p(t) for t in spec.get("closing", [])]
    if spec.get("footnote"):
        rows.append(p(spec["footnote"], "0 0 20px 0", 12, c["muted"]))
    rows.append(f'<tr><td style="padding:0 0 6px 0;font-size:0;line-height:0;">{line(1)}</td></tr>')
    return (f'<table role="presentation" width="{W}" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:{W}px;border-collapse:collapse;background-color:#ffffff;"><tr><td style="padding:8px 37px 0 37px;">'
            f'<table role="presentation" width="{inner}" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:{inner}px;border-collapse:collapse;">' + "\n".join(rows) + "</table></td></tr></table>")


def inspect(fragment: str) -> list[str]:
    errs = []
    for m in re.finditer(r'<img[^>]+src="([^"]+)"', fragment):
        if not m.group(1).startswith("cid:"):
            errs.append(f"картинка не вложена в письмо: {m.group(1)} — у адресатов она не загрузится")
    for m in re.finditer(r'href="([^"]+)"', fragment):
        if not m.group(1).startswith(("https://", "mailto:")):
            errs.append(f"ссылка не https: {m.group(1)}")
    if MARKER_RE.search(re.sub(r"<[^>]+>", " ", fragment)):
        errs.append("в тексте письма служебный маркер [ПРОВЕРИТЬ…] — сначала закрыть или перевести в понятную оговорку")
    if FINAL_RE.search(re.sub(r"<[^>]+>", " ", fragment)):
        errs.append("формулировка «финальный / готов к …» — материал остаётся черновиком юриста")
    if re.search(r"<(script|link|style)\b", fragment, re.IGNORECASE):
        errs.append("script/link/style в письме — почтовые клиенты их вырежут; только inline-стили")
    return errs


def preview_html(fragment: str, preview_png: str) -> str:
    """Страница для просмотра письма в браузере (картинка с диска вместо cid)."""
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:20px;background:#fff">'
            + fragment.replace("cid:preview", Path(preview_png).name) + "</body></html>")


# ---------- превью ----------

def preview(slide_png: str | Path, label: str, theme: dict, out: str | Path, size=(1200, 675)) -> Path:
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(slide_png).convert("RGB").resize(size, Image.LANCZOS)
    d = ImageDraw.Draw(im, "RGBA")
    col = tuple(int(theme["colors"]["primary"][i:i + 2], 16) for i in (1, 3, 5))
    font = None
    for name in ("arialbd.ttf", "tahomabd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, round(size[0] * 0.0175))
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    w = d.textlength(label, font=font)
    right = size[0] - 30
    cx, cy, r = right - w / 2, round(size[1] * 0.755), round(size[1] * 0.086)
    d.ellipse((cx - r - 8, cy - r - 8, cx + r + 8, cy + r + 8), fill=col + (60,))
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col + (255,))
    d.polygon([(cx - r * .31, cy - r * .52), (cx - r * .31, cy + r * .52), (cx + r * .55, cy)], fill="white")
    d.text((right - w, cy + r + 18), label, font=font, fill=col)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return Path(out)


# ---------- ссылка ----------

UNC_RE = re.compile(r"^\\\\([^\\@]+)(@SSL)?(?:@\d+)?\\DavWWWRoot\\(.+)$", re.IGNORECASE)


def link(path: str) -> str:
    """UNC/WebDAV-путь SharePoint (\\\\host@SSL\\DavWWWRoot\\sites\\…) → https-ссылка; https оставляет как есть."""
    path = path.strip().strip('"')
    if path.lower().startswith(("https://", "http://")):
        return path
    m = UNC_RE.match(path)
    if not m:
        raise ValueError("не похоже на UNC-путь SharePoint (\\\\host@SSL\\DavWWWRoot\\…) или https-ссылку")
    host, rest = m.group(1), m.group(3).replace("\\", "/")
    return f"https://{host}/" + "/".join(quote(seg) for seg in rest.split("/"))


def host(url: str) -> str:
    return urlparse(url).hostname or ""


def check_link(url: str, allowed_hosts: set[str] | None = None) -> dict:
    """HEAD-запрос с учётной записью Windows: доступность и откроется ли файл в браузере, а не скачается.
    Учётные данные уходят только на корпоративные хосты (allowed_hosts): хост из UNC-пути юриста
    или corporate_hosts темы профиля. Остальные адреса не проверяются."""
    if host(url).lower() not in {h.lower() for h in (allowed_hosts or set())}:
        return {"checked": False, "reason": f"хост {host(url)} не корпоративный (нет в corporate_hosts темы и не из UNC-пути) — "
                                            "проверку с доменной учётной записью не выполняю"}
    if sys.platform != "win32":
        return {"checked": False, "reason": "проверка с доменной учётной записью доступна только в Windows"}
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
          "try{$r=Invoke-WebRequest -Uri $env:BC_URL -Method Head -UseDefaultCredentials -UseBasicParsing -TimeoutSec 30;"
          "\"$($r.StatusCode)|$($r.Headers['Content-Type'])|$($r.Headers['Content-Disposition'])|$($r.Headers['X-Download-Options'])\"}"
          "catch{\"ERR|$($_.Exception.Message)\"}")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**os.environ, "BC_URL": url})
    parts = (r.stdout.strip() or "ERR|нет ответа").split("|")
    if parts[0] == "ERR":
        return {"checked": True, "ok": False, "reason": parts[1] if len(parts) > 1 else ""}
    status, ctype, disp, xdl = (parts + ["", "", ""])[:4]
    inline = "attachment" not in disp.lower() and "noopen" not in xdl.lower()
    return {"checked": True, "ok": status == "200", "status": status, "content_type": ctype, "inline": inline}


# ---------- .msg через Outlook ----------

PS_MSG = r"""
param($body, $png, $out, $template, $subject)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$frag = Get-Content -Encoding UTF8 -Raw $body
$ol = New-Object -ComObject Outlook.Application
if ($template) { $m = $ol.CreateItemFromTemplate($template) } else { $m = $ol.CreateItem(0) }
if ($subject) { $m.Subject = $subject }
if ($png) {
  $att = $m.Attachments.Add($png, 1, 0)
  $att.PropertyAccessor.SetProperty("http://schemas.microsoft.com/mapi/proptag/0x3712001F", "preview")
  $att.PropertyAccessor.SetProperty("http://schemas.microsoft.com/mapi/proptag/0x7FFE000B", $true)
}
$h = $m.HTMLBody
if (-not $h) { $h = "<html><body></body></html>" }
$mt = ([regex]'<body[^>]*>').Match($h)
if ($mt.Success) { $m.HTMLBody = $h.Substring(0, $mt.Index + $mt.Length) + $frag + $h.Substring($mt.Index + $mt.Length) }
else { $m.HTMLBody = "<html><body>" + $frag + "</body></html>" }
$m.SaveAs($out, 9)
$m.Close(1)
$chk = $ol.CreateItemFromTemplate($out)
"SUBJECT|" + $chk.Subject
"ATTACH|" + $chk.Attachments.Count
"CHARS|" + $chk.HTMLBody.Length
$chk.Close(1)
"""


def msg(body_html: str | Path, out: str | Path, preview_png: str | Path | None = None,
        template: str | Path | None = None, subject: str | None = None) -> dict:
    """Собрать письмо в .msg (Outlook, Windows): тело вставляется над подписью шаблона юриста.
    Письмо только сохраняется — отправку делает юрист."""
    if sys.platform != "win32":
        raise RuntimeError(".msg собирается через Outlook в Windows; на другой ОС отдайте юристу HTML")
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig") as f:
        f.write(PS_MSG)
        script = f.name
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script,
            str(Path(body_html).resolve()), str(Path(preview_png).resolve()) if preview_png else "",
            str(Path(out).resolve()), str(Path(template).resolve()) if template else "", subject or ""]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    Path(script).unlink(missing_ok=True)
    info = dict(line.split("|", 1) for line in r.stdout.splitlines() if "|" in line)
    if r.returncode or "SUBJECT" not in info:
        raise RuntimeError(f"Outlook не собрал письмо: {r.stderr.strip()[:400]}")
    return {"out": str(out), "subject": info["SUBJECT"], "attachments": int(info.get("ATTACH", 0))}
