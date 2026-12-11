# tools/business_comm/media — медиапакет business-communication

Детерминированная часть медиапакета: тема, интерактивная колода, озвучка, видео, письмо. Порядок работы и правила описаны в `references/business-communication-cards/09-media-package.md`. Здесь только команды и форматы файлов.

| Файл | Что делает |
|---|---|
| `theme.py`, `default_theme.yaml` | тема `brand_theme.v1`: явный `--theme` → `profile/knowledge/brand/theme.yaml` → нейтральная |
| `deck_shell.html`, `deck.py` | оболочка колоды (рантайм, классы, печать), заготовка из content model, проверка D01–D07, экспорт PDF/PNG (Edge/Chrome headless + PyMuPDF) |
| `voice.py` | тексты озвучки, docx для юриста, забор правок, статус клипов по хешам, задание исполнителю |
| `video.py` | команды ffmpeg (сегмент на слайд + склейка), сборка при наличии ffmpeg, длительность файла |
| `mail.py` | HTML-письмо под Outlook, превью с ▶, UNC → https и проверка ссылки, `.msg` через Outlook (только SaveAs) |
| `media.py` | CLI ко всему перечисленному (список команд — в docstring) |

## `theme.yaml` (brand_theme.v1)

```yaml
schema: brand_theme.v1
status: draft            # confirmed — после подтверждения юристом
name: <компания>
source: [<файлы брендбука, из которых взяты значения>]
font_stack: "<шрифт>, Arial, sans-serif"
colors: {primary: "#RRGGBB", ink: "#RRGGBB", muted: "#RRGGBB", bg: "#RRGGBB", surface: "#RRGGBB", accent: "#RRGGBB"}
gradient: ["#RRGGBB", "#RRGGBB", ...]   # полоса внизу слайда, линии, разделитель в письме
logo: logo.svg                          # путь относительно theme.yaml; в колоду копируется в assets/
email: {width: 600, button_radius: 40}
corporate_hosts: [<портал>]           # только на них mail link --check шлёт доменную учётную запись
video_bg: "#RRGGBB"                    # фон сегмента с видео-вступлением (по умолчанию colors.ink)
```

## `voiceover.yaml`

```yaml
title: <название материала>
intro_video: true        # клип 00 — видео (аватар), остальные — mp3
clips:
  - {n: 0, title: Титул, text: "..."}
  - {n: 1, title: <заголовок слайда 1>, text: "..."}
```

Номера клипов идут подряд с 0 и совпадают с номерами слайдов. `audio_manifest.json` пишет исполнитель озвучки: `{"clips": [{"file": "01.mp3", "text_sha1": "<из voiceover.json>"}]}`. По нему `voice status` находит устаревшие клипы.

## `<папка колоды>/media/consent.yaml` (если озвучивает внешний сервис)

```yaml
service: <сервис синтеза речи / аватара>
transfers: [text, voice, face]
date: YYYY-MM-DD
lawyer_quote: «<реплика юриста с согласием>»
```

Без этого файла `voice brief` для внешнего исполнителя не формируется. Если озвучивает сам юрист или локальный инструмент, ставится `--internal`.

## Раздача колоды

`deck business-copy index.html --out <для бизнеса>.html` — копия без заметок докладчика. Копия с заметками остаётся у юриста. `deck export` и `deck check` с `--decision-ref "case-context.md::<цитата>"` используются, когда юрист снял метку черновика.

## `mail.yaml`

```yaml
subject: <тема>
greeting: Коллеги, добрый день!
paragraphs: ["...", "... **жирное** ..."]
cta: {url: "https://...", label: Смотреть видео, note: "9 минут 51 секунда", alt: "<подпись картинки>"}
takeaways: {title: "Главное: ...", items: [{title: "...", sub: "..."}]}   # до 4 карточек
closing: ["..."]
footnote: Материал внутренний, пожалуйста, не пересылайте его за пределы компании.
```

## Ограничения окружения

- Экспорт PDF требует Edge или Chrome. PNG делается через PyMuPDF.
- Видео собирается только при установленном ffmpeg. Без него `video plan` печатает команды для исполнителя. Ставить ffmpeg можно только с согласия юриста.
- `mail msg` и `mail link --check` работают в Windows: первая через Outlook COM, вторая через HEAD-запрос с доменной учётной записью. На другой ОС юристу отдаётся `body.html` и превью.
