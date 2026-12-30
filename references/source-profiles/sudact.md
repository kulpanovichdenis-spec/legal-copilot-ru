---
id: sudact
kind: specialized_provider
jurisdictions: [RU]
capabilities: [court_practice_search, court_documents, public_full_text]
access: api
authority_level: secondary_public_aggregator
adapter: sudact
connection_ref: sudact
protocol_refs:
  - references/web-research-tools.md
  - references/court-decision-analysis.md
  - references/case-law-search.md
fallbacks: [kad-arbitr, vsrf, sudrf]
health_probe: court_autocomplete
rate_limits: one_request_per_second_500_per_day
auth: null
status: active
data_policy: public_only
verification_roles: [navigation, web_discovery, case_law_verification]
coverage:
  document_types: [published_court_decisions]
  full_text: conditional
  historical_versions: no
  current_status: conditional
  pinpoint: yes
  provenance: conditional
norm_verification:
  eligible: false
  mode: not_eligible
  requires: []
  verified_tools: []
  last_smoke_at: null
  limitations: [court_practice_only, public_aggregator_not_official_portal, procedural_history_may_be_incomplete, verify_case_status_in_official_card_when_available]
---

# СудАкт

Бесплатный публичный агрегатор судебных актов. Нужен прежде всего ради практики,
которой нет в других базах: первая инстанция и апелляция арбитражных судов, суды
общей юрисдикции, мировые судьи. Место в порядке источников — после локальной
базы, КонсультантПлюс и Casus. Сам сайт сообщает, что получает акты
с официальных сайтов судов и не редактирует их, однако он не является
официальным первоисточником.

Допустимо предварительно подтвердить существование акта, его реквизиты и текст
по открытой странице СудАкта. Прохождение по инстанциям, отмену/изменение и
актуальный статус дела по возможности сверять по КАД, сайту ВС РФ или порталу
соответствующего суда. Если официальный источник недоступен, разрешено сослаться
на СудАкт с явной пометкой `secondary_public_aggregator` и указанием, что
процессуальный статус независимо не проверен.

## Инструменты Overlay

- `sudact_search` — поиск в одном разделе: `arbitral`, `regular` (суды общей
  юрисдикции), `magistrate`, `vsrf`. Поиск буквальный, все слова должны быть в акте:
  2–4 характерных слова, статья — отдельно в `article` («333 ГК»).
- `sudact_find_case` — акты по точному номеру дела; чужие номера отдельно.
- `sudact_get_decision` — акт по ссылке: шапка и резолютивная часть, `view=full` —
  весь текст, `find` — нужное место.

Правила:

- Один вопрос юриста — один поиск, при необходимости с уточнением. Сплошной сбор и
  массовая выгрузка актов запрещены: адрес поиска закрыт для роботов в `robots.txt`,
  а база целиком охраняется (ст. 1334, 1335.1 ГК РФ). Капчу не обходить.
- В запрос не передавать наименования сторон и факты нашего дела; номер дела —
  только когда ищется именно оно.
- `FAILED` — сбой или негодный фильтр, а не отсутствие практики. `NO_EXACT_MATCH` —
  по точному запросу ничего нет; `relaxed_examples` результатами не считать.
- Заголовок карточки неточен: суд, номер дела и дату брать из текста акта. О позиции
  суда говорить только после чтения мотивировки (`view=full` или `find`).
- Фильтр по статье находит акты, где она упомянута, а не споры о ней.
- Пленумов, обзоров ВС и постановлений Президиума ВАС в поиске нет.

Подключение бесплатное, без ключа, и включено по умолчанию, в том числе после
обновления у тех, чей `profile/settings/connections.yaml` создан раньше. Выключить:
`python -m tools.legal_overlay.connection_setup disable sudact --confirm-write`
(обратно — `enable`), затем перезапустить сессию. Происхождение кода — `THIRD_PARTY_NOTICES.md`.
