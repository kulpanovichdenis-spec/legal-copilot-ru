# Legal Copilot

[Русский](README.md) · **English**

> 📖 **[Interactive User Guide (in Russian)](https://legal-copilot-guide-ru.astutecypress128.chatgpt.site/)**
>
> Step-by-step instructions for installing Legal Copilot, connecting services and legal databases, working with documents and anonymizing them. Includes video tutorials and sample prompts.

**Legal Copilot** is a collection of legal playbooks, agent skills and tools for practicing lawyers and in-house teams. It helps a lawyer move from a question and a set of documents to a draft that can be checked against its sources. It also supports matter tracking, deadlines, communication with business teams and reuse of reviewed work.

It works with Claude Cowork, Claude Code, OpenAI Codex and compatible agent environments. **Russian law is the primary jurisdiction.** The [skills and playbooks are written in Russian](#why-the-skills-and-playbooks-are-in-russian).

**All outputs are drafts.** A lawyer makes the final decision, approves the result and controls any external action.

## 🎬 Video tutorials

Short video demonstrations (MP4, currently in Russian):

- [Getting started: installation, setup and first contract task](https://github.com/kulpanovichdenis-spec/legal-copilot-ru/releases/download/video-tutorials-v1/01-legal-copilot-getting-started-ru.mp4) — 1:37.
- [Reviewing documents in 1C and Word](https://github.com/kulpanovichdenis-spec/legal-copilot-ru/releases/download/video-tutorials-v1/02-legal-copilot-1c-word-review-ru.mp4) — 1:06.
- [Anonymization: a single contract and a whole matter](https://github.com/kulpanovichdenis-spec/legal-copilot-ru/releases/download/video-tutorials-v1/03-legal-copilot-anonymizer-ru.mp4) — 2:22.

[Catalog with covers and descriptions (RU/EN)](docs/VIDEO_TUTORIALS.md) · [Separate tutorial release](https://github.com/kulpanovichdenis-spec/legal-copilot-ru/releases/tag/video-tutorials-v1). Videos are not bundled with the software.

### Start with a concrete example

A payment clause still says “30 days,” but an amendment replaces *acceptance* with *delivery*. A good review identifies both passages, explains the change and asks whether the parties intended it. If the original is missing, the reviewer should ask for it before claiming the terms changed.

- [Follow this example through Legal Desk](docs/LEGAL_DESK.en.md), a proposed on-premises platform for in-house legal teams. Legal Copilot supplies the methods and works independently of the platform.
- [Review a document in Word](https://github.com/kulpanovichdenis-spec/Word-Add-in-Copilot-Public/blob/main/README.en.md) with the separate Windows add-in. If the approval system supports in-place Word editing, the lawyer can make tracked edits without manually exporting and uploading a copy.
- Inspect the [source verifier](.claude/agents/source-verifier.md) and [adversarial researcher](.claude/agents/adversarial-researcher.md) to see how independent review works.

[Capabilities](#capabilities) · [Review agents](#independent-review-agents) · [Integrations](#sources-and-integrations) · [Setup](#installation-and-first-run) · [Usage](#using-legal-copilot) · [License](#license)

> © 2026 Denis Kulpanovich · [kulpanovich@yandex.ru](mailto:kulpanovich@yandex.ru). The **Personal and Legal Professional Use License** permits free personal, educational and individual professional use, including work for an employer or client. Enterprise deployment and commercialization require separate licensing. See the [full terms](LICENSE).

## Why the skills and playbooks are in Russian

I wrote the legal instructions in Russian to use the same terminology I encounter in court decisions, legal scholarship and day-to-day business practice. For example, an English summary might use *claim* for both *претензия* (a demand addressed to the counterparty) and *иск* (a claim brought before a court). The distinction matters when the agent has to choose which document to draft.

My working assumption is that keeping the instructions, source documents and draft in the same language reduces the risk of losing those distinctions in translation. I haven’t tested whether it improves model accuracy.

I also considered writing the technical instructions in English. I kept them in Russian so I can work on a playbook and the instructions that run it without switching languages.

For another jurisdiction, I would keep the workflow structure and work with local lawyers to adapt the terminology, sources and review criteria to their practice.

## Capabilities

Each workflow takes source material and a task description and produces a reviewable draft with notes for counsel.

### Contracts and counterparties

- Draft agreements, amendments and schedules. Adapt an existing contract or company template to the transaction.
- Review a clause or a complete draft, summarize the contract, prepare a risk table and propose alternative language.
- In the structured review mode for the separate Word add-in, tie comments to verbatim passages for review and individual application by the lawyer.
- Prepare schedules of disputed terms and correspondence with the counterparty.
- Adapt wording from the lawyer’s personal library of approved clauses.
- Build an Excel timeline of transaction milestones.
- Check counterparty details and prepare an extended due diligence file when needed.

### Transaction due diligence

- Define the review scope for pharmaceutical asset transactions and generate a document request list based on the deal structure.
- Analyze files in a local data room, track new arrivals and identify missing documents.
- Tie material facts to documents, pages and quotations. Flag conflicting facts and gaps in the evidence.
- Assess risks and potential deal consequences, draft a diligence report and carry verified findings into contract drafting.

### Corporate governance

- Create a local company profile. Extract rules on decision-making powers, quorum, voting, meetings and confirmation of resolutions from the charter, with page and clause references and quotations.
- Compare charter provisions with current legislation. Flag conflicts, gaps and potentially outdated provisions.
- Distinguish rules in the charter, internal policies and shareholder agreements. Produce matrices of authority, voting, meetings and resolution formalities.

### Claims and litigation

- Identify the type of proceeding, court level, venue, specific court and filing fee.
- Draft demand letters, statements of claim, defenses, objections, motions, appeals, settlements and submissions in Russian administrative offense proceedings.
- Build a chronology and map facts, claims and evidence. Extract machine-readable records from case files for later work.
- Find decisions on a legal issue and assess their authority, relevance and consistency. Produce reproducible statistics on decisions by a particular Russian commercial court judge.
- Develop the strongest opposing arguments and test the proposed position.
- Track deadlines and flag uncertain dates, missed deadlines and events blocking progress.

### Legal research

- Prepare opinions and memoranda with conclusions, risks and sources. Draft digests and reviews of supplied material, then use `business-communication` to present them to business users.
- Separate facts, legal questions, legislation, decisions, scholarship and internal materials.
- Find and classify case law, including adverse decisions. Consult connected collections of legal scholarship and internal knowledge.
- Check whether a cited source supports the proposition, which version of a provision applies, the document’s status and the exact passage cited.
- Explicitly mark unverified points and missing information for follow-up.

### Government requests and regulation

- Examine an agency’s request or demand and prepare a structured draft response.
- Review the grounds and procedures for regulatory inspections under Russian Federal Law 248-FZ.
- Analyze technical regulation, product nonconformity, suspension of sales and recalls under Federal Law 184-FZ.

### Advertising review

- Review advertisements under the rules of Russia, Uzbekistan and Kazakhstan, keeping the jurisdictions separate.
- Check pharmaceutical and dietary supplement advertising. Russian workflows also cover medical services, medical devices and online advertising.
- Find and assess decisions of Russia’s Federal Antimonopoly Service (FAS).
- Flag risky claims, missing warnings and other compliance issues. Propose edits and provide a risk assessment with sources and recommendations.

### Pharmaceutical compliance

- Review risks for pharmaceutical companies and account for internal policies when a local company knowledge base is configured.
- Keep policy originals, knowledge cards and the search index in `profile/knowledge/compliance/` outside version control.

### Personal data

- Review business processes under Russian personal data rules. Identify purposes, categories of data and individuals, operations, legal bases, recipients and retention periods.
- Examine consent, notices, localization and international transfers. Cover employees, customers, counterparty representatives and minors.
- Assess cookies, CRM, mobile apps, video surveillance, biometrics, cloud services and AI models.
- Review processor and subprocessor arrangements, data processing agreements and relevant contract clauses.
- Analyze data subject requests, breaches and other incidents. Draft an assessment of risks and recommended actions.

### Trademarks and media rights

- Run preliminary trademark searches for word marks and assess the likelihood of confusion.
- Review proposed commercial uses of individual photos, illustrations and videos from stock libraries.
- Check the terms for AI-generated material, including services accessed through aggregators. Consider the service, plan, license and intended use.
- Examine attribution, editorial restrictions, input and reference image rights, AI disclosure requirements, watermarks, C2PA and other provenance information.
- Report whether the proposed use is permitted, conditional, prohibited or unclear given the available evidence.

### Matters and personal knowledge

`workflow/` holds active assignments, source documents, case context, deadlines and drafts. `profile/` holds reusable information about the company, products, governance documents, signing authority, clauses and examples.

- Sort incoming documents into matters. Build a matter summary, chronology, evidence map and document index so a lawyer can trace a fact or investigate a contradiction.
- Turn company and product documents into structured knowledge cards.
- Save approved clauses and de-identified examples in the personal library.
- Extract de-identified case studies and possible reusable practices from completed matters. Verify current facts and law again when reusing prior work.

### Legal operations and communication

- Build, review or update a legal budget. Compare actual and forecast expenditure, model savings and prepare a rationale for Finance.
- Map existing legal processes, locate bottlenecks and decide what to eliminate, simplify, standardize or automate.
- Select candidate tasks for AI or automation, identify points requiring legal oversight and plan a pilot.
- Prepare training programs, slides, handouts and speaker notes.
- Use substantiated metrics to explain the legal team’s contribution. Prepare reports, executive presentations, decision briefs and updates on inspections, disputes and other material events.

### Feedback and improvement

- Compare a draft with the lawyer’s revision, group material changes and investigate why they were made.
- Associate feedback with the relevant practice area. Analyze repeated edits, known issues and feature usage over time.
- Produce periodic quality reviews and propose specific changes to instructions, templates and supporting material.
- Apply changes only after user approval, record the decisions and add regression checks for recurring errors.

### Local processing and de-identification

- Monitor designated folders and process new files on the user’s computer. Prepare matter documents, product and company materials, library items and counterparty review requests.
- Extract text from documents, spreadsheets, slides, PDFs and images. Use local OCR for scans.
- Create a de-identified copy in full or analytical mode. Analytical mode preserves amounts, dates and time periods needed for analysis.
- Keep the replacement dictionary separate from the processed text. This lets a lawyer share only the processed copy with a model and restore the original values in the resulting draft.
- Report processing errors and flag empty results. Manually check sensitive material before sharing it. Local preprocessing does not mean that the selected model runs locally.

## Independent review agents

In supported environments the main workflow can delegate isolated steps to specialist agents.

| Agent | Assignment |
| --- | --- |
| `intake-classifier` | Classify incoming documents and extract key fields using a fixed schema. Return uncertain cases to the main agent. |
| `source-verifier` | Independently open the cited material, check its identifiers and test whether it supports a specific legal claim. |
| `adversarial-researcher` | Construct the strongest opposing position and find unfavorable decisions without seeing the initial conclusion or draft. |
| `consistency-checker` | Identify contradictions, conflicting accounts of the facts and incompatible conclusions across a complex document. |

These reviewers have read-only roles. They cannot change files, approve legal positions or take external actions. The main workflow consolidates their reports for the lawyer. Active definitions live in `.claude/agents/` and `.codex/agents/`. The top-level `agents/` directory contains non-executable scenario drafts.

## Repository structure

| Location | Purpose |
| --- | --- |
| `CLAUDE.md` and `AGENTS.md` | Shared practice rules and the entry point for Codex and compatible agents |
| `README.md` and `README.en.md` | Russian and English project guides |
| `SETUP.md`, `INSTALL-SPLIT.md` and `requirements.txt` | Deployment, updates and dependencies |
| `LICENSE` | Terms of use |
| `skills/` and `.agents/skills/` | Canonical legal and system workflows and the discovery path for Codex |
| `references/` | Methods, playbooks, knowledge cards and rules for working with sources |
| `tools/` | Repeatable operations including Legal Overlay search, document assembly and checks, de-identification, deadline tracking, matter processing and tests |
| `templates/` | Templates for agents and sample preparation |
| `.claude/agents/`, `.codex/agents/` and `agents/` | Active subagents for the two environments and a separate collection of scenario drafts |
| `workflow/` | Local case files, documents and incoming queues |
| `profile/` | Local settings, knowledge, extensions and feedback |

Skills select the workflow for a task and load relevant reference material as needed. The repository includes a safe directory structure for queues. Working matter files stay out of Git. Updates preserve local settings, knowledge bases, clause libraries and document samples.

The project registers a single Model Context Protocol (MCP) endpoint, `legal-overlay`, in `.mcp.json` and `.codex/config.toml`. Database paths, connection settings and references to secrets live in `profile/settings/`. Keep credentials out of Git.

## Sources and integrations

**Legal Overlay** connects agents to the resources you configure. Its use is optional. Legal databases and working collections are not included. Without connected databases, the agent must mark what it cannot check, explain research limits and avoid inventing legislation or case law.

### Included connectors

Claude and OpenAI Codex use the same MCP endpoint. Configure each source once for both clients.

| Connector | Purpose | Requirements |
| --- | --- | --- |
| `local-curated`, `local-verified` | Playbooks, cards and verified personal knowledge | Included methods are available immediately. Users supply their own knowledge. |
| `local-legal-ru-sqlite`, `local-legal-uz-sqlite`, `local-legal-doctrine-sqlite`, `local-legal-memory-sqlite` | Local legislation, decisions, jurisdiction-specific material, scholarship and internal legal knowledge | Supply a compatible database snapshot and its local path. Adapters are included. |
| `pravo-gov-ru` | Find and open official Russian legislation | Internet access, no API key |
| `fas` | Search and filter FAS advertising decisions | Internet access |
| `tavily` | Web search, page extraction and extended research | Your own API key |
| `dadata` | Look up a company or individual entrepreneur by INN, OGRN or OGRNIP | Your own keys |

Ekaterina Yakunenko of the [Делай RAG project](https://blog.delay-rag.ru/) created the third-party database used by `fas`. It is separate from this repository. Check the provider’s terms and restrictions before connecting it.

The same applies to ConsultantPlus, Casus, Glossa, PravoTech, Tavily, DaData and other external services. Use your own authorized credentials and observe each provider’s license. A connector can only work if its database exists at the configured path or its service is reachable with valid credentials.

### Optional sources

The primary external professional source is ConsultantPlus through an organization-provided MCP gateway. Set `CONSULTANT_PLUS_MCP_URL` or configure `profile/settings/connections.yaml`. Only read-only tools are available. The connector is off by default. GARANT is disabled.

Optional connectors for `glossa`, `casuslegal-unified`, specialist Casus collections and `pravotech-consultant` are disabled by default. Enable them only with authorized access, the necessary credentials and a successful connection check.

You can build a SQLite collection from your own material. Use the existing SQLite adapter and a source profile for a supported schema. For other schemas, implement a provider or adapter. The database stays outside the repository under your control. This approach also lets you add other local collections or external services without changing legal workflows.

The cards in `references/source-profiles/` describe how to connect to each source and when it may be used for discovery, navigation, commentary, case research or verification of a provision.

### How Legal Overlay works

The agent can discover available sources, pick one for a task and jurisdiction, test connectivity, search across providers and apply source-specific limits and citation rules. It distinguishes legislation, case law, commentary, internal documents and samples.

Claude and Codex share the `legal-overlay` namespace. Connection details remain local. To verify a provision, the overlay uses `route_norm_verification` to select an available route. See `references/source-hierarchy.md` for the evidentiary rules.

### Configuration

Claude Code uses `.mcp.json`. Codex uses `.codex/config.toml`. Store local paths, connection parameters and references to environment variables in `profile/settings/`. Do not commit keys or passwords.

Check connector status locally without printing secrets.

```powershell
python -m tools.legal_overlay.connection_setup status
```

See `references/query-cookbook.md` for routing, `references/source-hierarchy.md` for source authority and the [Legal Overlay guide](tools/legal_overlay/README.md) for implementation details.

## Installation and first run

[Step-by-step installation and setup check (in Russian)](https://legal-copilot-guide-ru.astutecypress128.chatgpt.site/#install)

The automated setup targets Windows. On other operating systems, check commands and dependencies for compatibility before proceeding.

Open Codex or Claude Code in any folder and send this request:

> Install Legal Copilot using https://github.com/kulpanovichdenis-spec/legal-copilot-ru/blob/main/SETUP.md. Start with step 0.

The agent checks for Git, offers to install it if needed, then downloads and configures the project. No GitHub account is required. Avoid Download ZIP because it has no version history and cannot be updated.

To clone the repository yourself:

```powershell
git clone https://github.com/kulpanovichdenis-spec/legal-copilot-ru.git legal-copilot
cd legal-copilot
```

Open the cloned directory as a workspace in Claude Code or OpenAI Codex. Ask the agent to run `setup`. The Russian requests “Разверни legal-copilot”, “установи проект” and “подними проект” are also recognized.

The setup workflow reads the project instructions, checks the environment, installs dependencies, configures skills, checks the shared folder watcher and runs general tests. Before creating a Windows startup task, the agent shows its parameters and asks for confirmation.

If setup needs a system confirmation, service login, local path or key, the agent should explain the step and wait. Never send secrets or passwords through chat.

Basic use does not require additional legal databases, external research services or personal collections. Standard Windows setup checks for Tesseract OCR and, with permission, installs it with `rus` and `eng` language support for local OCR and document de-identification. Larger optional components such as Docling are installed separately as needed.

See the [setup and troubleshooting guide](SETUP.md) and [standalone installation and update instructions](INSTALL-SPLIT.md).

### Updates

In an existing installation, ask the agent to check for and install updates.

> Проверь обновление и установи.

The `self-update` skill shows the changes and asks for confirmation before applying them. Updates preserve working documents in `workflow/` and user settings in `profile/`.

If your folder came from a ZIP archive or an old source, send this request from any folder:

> Check my Legal Copilot folder using https://github.com/kulpanovichdenis-spec/legal-copilot-ru/blob/main/SETUP.md, step 0. If it cannot be updated, offer a migration and keep my settings and documents.

The agent prepares an updatable copy next to it, transfers your data and verifies it. The old folder stays unchanged.

## Using Legal Copilot

Open the project folder in Claude Cowork, Claude Code or OpenAI Codex. Once set up, describe the task in ordinary language. Examples include the following.

- “Review this contract and prepare a risk table.”
- “Draft an amendment.”
- “Find case law on this question.”
- “Prepare a legal opinion.”
- “Sort these incoming documents by matter.”
- “Show upcoming deadlines.”
- “Review this advertisement.”
- “Prepare slides for the business team.”

The agent should select the workflow, ask for missing inputs, load the appropriate methods and available sources, and distinguish verified information from assumptions and gaps. It should produce the requested format, save working files under `workflow/` and flag limitations, unchecked sources and decisions for counsel.

You can request a particular skill, tool or MCP command explicitly. Normally the agent selects it. Claude and Codex use the same underlying methods, but available functions depend on file, tool, browser and source access. The agent should disclose anything it could not do. The lawyer retains final review, approval and control over external communication.

## Documentation

The agent loads the relevant instructions during routine work. Most project documentation is in Russian.

| Goal | Start here |
| --- | --- |
| Install or update | [SETUP.md](SETUP.md) and [INSTALL-SPLIT.md](INSTALL-SPLIT.md) |
| Understand agent rules | `CLAUDE.md` and `AGENTS.md` |
| Explore legal workflows | `skills/` |
| Find playbooks and source rules | `references/` |
| Understand the integration layer | [Legal Overlay](tools/legal_overlay/README.md) |
| Configure personal knowledge | `profile/README.md` |
| Understand matter folders | `workflow/README.md` |
| Explore the proposed in-house platform | [Legal Desk architecture](docs/LEGAL_DESK.en.md) |

## License

The **Personal and Legal Professional Use License** governs access and use. This English summary is for convenience. Refer to the [license](LICENSE) for the full terms.

The following uses are free of charge.

- Personal use, education and professional development.
- Individual legal work, including paid services for an employer or a client.
- Modifications for your own use and automation of your own professional work, including on an employer’s infrastructure.
- Noncommercial redistribution of the original, unmodified project under the same license.

A separate commercial license is required to sell or license the project, charge for access, offer SaaS or hosted or managed services, incorporate the project or a substantial part into a commercial software product, redistribute modified versions or otherwise commercialize the project or derivatives.

**Individual professional use.** Lawyers may use Legal Copilot in paid practice, on employer equipment and to automate their own work. Independent use by several lawyers does not by itself constitute enterprise deployment.

**Enterprise deployment.** Organizations need a separate written license from the rights holder to use Legal Copilot or substantial components to build or operate corporate information systems, centralized services or departmental automation, including systems for an in-house legal team. This applies even to free, employee-only access.

See [third-party notices](THIRD_PARTY_NOTICES.md) for separately licensed materials.
