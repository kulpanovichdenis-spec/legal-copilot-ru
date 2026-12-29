# How Legal Copilot fits into Legal Desk

[Русский](LEGAL_DESK.md) · **English** · [Back to Legal Copilot](../README.en.md)

**Legal Desk** is a proposed platform for in-house legal teams, designed to run on a company’s own infrastructure. Employees could look up a policy or send a question to counsel with the relevant documents. Lawyers could review the history of a matter and the evidence behind each proposed edit. Heads of legal could see workload, turnaround time, quality and cost by service.

> **Status as of December 29, 2026.** This page describes the proposed platform. Two projects are already public. [Legal Copilot](../README.en.md) for individual lawyers and the [AI legal assistant](https://github.com/kulpanovichdenis-spec/ai-legal) for employee self-service. Each can be used independently under its own license. The integrated platform, server-side agents and management reporting are still in design.

## One contract, two different requests

The signed contract requires payment **within 30 days of acceptance**. A draft amendment changes this to **within 30 days of delivery**. Suppose the supplier delivers the goods on March 1 and the buyer accepts them on March 6. The number of days stays the same, but the proposed payment period starts five days earlier.

**“What changed?”** The AI legal assistant shows both clauses and links to the relevant versions. If the employee uploads only the draft, the assistant asks for the signed contract. When the service catalog permits this comparison, the employee can get an answer directly in the portal without opening a legal request.

**“Can we accept this change? If not, please revise the clause and draft an email to the supplier.”** This calls for legal judgment. The assistant offers to open a request. The employee selects the documents, reviews the request and confirms submission. No task is created until then.

For questions received by email or chat, Legal Ops checks whether the service catalog permits self-service. If it does, the assistant replies in the original channel and identifies the answer as AI-generated. If the employee asks for human review, counsel receives the original question, the answer and the sources used.

### How the legal team handles the request

1. **Intake.** The Intake agent reads the request from the portal, email or Bitrix24, checks for duplicates and asks for missing materials.
2. **Matter history.** Legal Ops works across the department. It locates earlier negotiations with the supplier where access permits, links the request to the matter and identifies the applicable procedure and Bitrix24 Flow in the service catalog.
3. **Assignment.** The Project Manager (PM) owns the individual request. The PM first checks who handled the negotiations, then considers assigned responsibilities, availability, backup assignments and workload. The PM asks for both the revised clause and the email.
4. **Drafting.** The Junior agent follows the PM’s instructions and applies a Legal Copilot contract playbook. It compares the clauses, explains the effect of the change and drafts wording that preserves the original payment trigger. It includes sources and flags questions for counsel.
5. **Review.** The PM checks that both deliverables are present. Where the playbook calls for independent review, the Reviewer gets the assignment, source documents and draft without the drafter’s rationale. The Reviewer checks the findings against the sources. A change to the underlying document triggers a fresh check of affected findings.
6. **Response and closure.** Counsel decides what to recommend, edits the drafts and sends the response to the requester. The PM records delivery in Legal Desk Core and Bitrix24. The requester can accept the work and close the task or ask for revisions. Sending the response alone does not close the task.

## Where people work

| Role | Proposed working environment |
|---|---|
| Business user | In the self-service portal, employees can run an initial advertising review, summarize a contract, look up a policy, draft a document or request help from counsel. They can track deadlines, clarification requests and results. |
| Lawyer | In the first two phases, lawyers use a local Legal Copilot project in Codex with access to authorized server tools. Legal Workspace is planned as an alternative client. Documents open in familiar applications. |
| Legal Desk administrator | The administration portal provides service settings, limits, processing rules, report preparation and checks on data completeness. |
| Head of legal | A management portal provides the same report versions for review, period comparisons and access to the supporting data the user is authorized to see. |

Legal Assistant hosts the three web portals for business users, administrators and heads of legal. IT and security staff have a separate technical mode for configuring connections. This role alone grants no access to matter files or correspondence.

**Bitrix24.** Each confirmed request has one main task. The initial design includes six Flows. The Flow sets the deadline and the PM assigns a lawyer. Internal agent calls do not create extra tasks for employees.

**1C.** Approvals stay in 1C and follow its deadlines. An email copy of a notification does not create a duplicate in Bitrix24. A separate request in the same email to draft a demand letter is handled on its own.

**Individual work.** A lawyer’s conversation with Copilot does not open a legal request. To hand work over to the server, the lawyer confirms the objective, document versions and expected result. Once accepted, the work can continue after Codex closes. The lawyer retains control over signatures and external actions.

## How the platform works

- **Legal Desk Core** connects requests, tasks, document versions, decisions and delivery records. One matter can include several requests. Core checks permissions and links to originals in the systems that hold them.
- **Server-side agents** divide responsibility for department operations, individual matters and execution. The Dispatcher runs approved steps and tracks their status. When a question needs several specialists, the PM combines their findings into one response.
- **Legal Copilot** gives lawyers and agents a shared library of playbooks, skills and verification tools. Legal Overlay connects them to authorized legal sources. The server handles enterprise integrations and enforces access rules.
- **The service catalog** defines how each service can be delivered, its deadlines and its quality criteria. For the same contract, a business user might request a quick comparison or ask counsel to negotiate terms.

### What the model receives

For each operation, the model gateway checks the user’s permissions, the content of the request, company policy and the intended recipient. These checks determine which processing modes are available.

| Mode | Data handling |
|---|---|
| Local | All processing stays within approved company infrastructure. |
| Authorized external | The gateway checks the full request and sends only permitted data to the external model. |
| Combined | A local model preprocesses the materials. The system replaces protected details and checks the resulting version. After authorized external analysis, the system restores the details inside the company. |

When a contract containing personal data requires anonymization, the system blocks direct submission to an external model. If the checks fail, no external transfer takes place. Installing Copilot locally does not by itself mean the model runs locally.

## What the head of legal can see

In the amendment example, the head of legal could distinguish time spent waiting for the signed contract from time spent on legal work. Across similar requests, the team could identify bottlenecks, measure how often work comes back for revision and estimate the cost of reviewing one amendment.

| Question | What the report includes |
|---|---|
| What did we spend directly? | External models, text recognition, search and other paid tools. Confirmed charges appear separately from estimates. |
| What is the full cost of the service? | Direct expenses, allocated infrastructure costs and the cost of lawyers’ time. The report shows the data sources and allocation method. |
| What changed after automation? | Comparisons of turnaround time, quality and cost across periods and ways of working. Forecasts state their assumptions and can be compared with actual results as data becomes available. |

### How one matter informs the next

The Supervisor reviews closed tasks, including work accepted without edits. If counsel restored the word “acceptance,” the team needs to know why. The reason might be specific to the deal or reflect a company-wide rule.

Matter files, observations and approved positions are stored separately. Lawyers can propose playbook changes in the Methodology web interface. Once reviewed and approved by the head of legal, the new version becomes available to the team.

---

[Legal Copilot](../README.en.md) · [AI legal assistant](https://github.com/kulpanovichdenis-spec/ai-legal) · [Legal Copilot license](../LICENSE)

Centralized organizational deployment of Legal Copilot requires a separate written license.
