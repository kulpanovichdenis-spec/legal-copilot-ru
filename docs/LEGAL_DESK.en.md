# How Legal Copilot fits into Legal Desk

[Русский](LEGAL_DESK.md) · **English** · [Back to Legal Copilot](../README.en.md)

**Legal Desk** is a proposed platform for in-house legal teams, designed to run on a company’s own infrastructure. A business user submits a request and receives an answer. Counsel can check the underlying sources and edit the document. The head of legal can see workload and what is holding up a response.

**[Legal Copilot](../README.en.md)** supplies the legal methods. When reviewing an amendment, for instance, it helps select the right playbook, compare the documents and explain each finding. Lawyers can also use it independently, including through the [Word add-in](https://github.com/kulpanovichdenis-spec/Word-Add-in-Copilot-Public/blob/main/README.en.md).

> **Status as of December 20, 2026.** This overview reflects technical concept v9 and subsequent decisions on agent responsibilities. Legal Copilot and the Word add-in are public. Legal Workspace has a Windows MVP, version 0.13. The server architecture below is a design. The components, integrations and data controls still need to be tested together.

## Reasons to run Legal Desk on company infrastructure

The signed contract may be in an approval system, the negotiation history in email and the acceptance record in an ERP system. Counsel needs all three. The person asking the question may have access to only one. The company may allow external models for general research while requiring deal documents to stay internal.

Legal Desk lets the company decide **who can see the source, which steps an agent may perform and where each step may run**. Internally hosted language models can handle sensitive work. Approved external models can handle eligible tasks. The lawyer works in the same interface throughout.

## Follow one request from intake to payment

Suppose procurement asks for a redlined amendment and a draft email to the supplier. The following terms are fictional.

| Signed agreement | Proposed amendment |
| --- | --- |
| Payment is due 30 days after **acceptance**. | Payment is due 30 days after **delivery**. |

When delivery precedes acceptance, payment could fall due earlier. A check that compares only the number of days would miss the change.

1. **Receive the request.** Intake identifies a legal task, checks for duplicates and passes it to the Project Manager (PM). If the signed agreement is missing, the PM asks Intake to obtain it. The draft alone cannot establish what changed.
2. **Define the work.** The PM records two deliverables, a redline and an email, assigns the work and identifies the versions available for review.
3. **Compare the terms.** The Junior Legal Agent selects a Legal Copilot playbook, locates both clauses and explains the effect. If procurement wants the original timing, the agent proposes restoring “acceptance” and drafts the email.
4. **Check both deliverables.** An independent reviewer gets the assignment, outputs and necessary sources without the drafting agent’s explanation. The reviewer checks citations and versions. A missing email leaves the assignment incomplete.
5. **Decide on the edit.** Counsel opens the document from the approval system in Word and selects the changes. Where the source system supports in-place editing, the lawyer can skip manual export and re-upload. A revised file must be checked again. Approval of the previous version does not carry over.
6. **Deliver and follow through.** Once sending is authorized, the platform records the recipient, version and delivery status. After signature, the payment deadline depends on the signed terms and the relevant confirmed event in the ERP system. If that event is missing, the date stays open.

## Components and responsibilities

A business user can retrieve an approved form directly through Legal Assistant. A request for a legal judgment follows the assignment process. An agent from another department can submit a request through Intake under the same access rules as other requesters.

```mermaid
flowchart TD
    A["Portal, email, Bitrix24, 1C"] --> C["Core · permissions, tasks and versions"]
    B["Counsel in Legal Workspace"] <--> C
    C <--> D["Server agents"]
    D --> P["Legal Copilot"]
    D --> G["Model gateway"]
    G --> L["Internal model"]
    G -->|If permitted| E["External model"]
```

| Component | Purpose |
| --- | --- |
| **Legal Assistant** | A business-facing web portal for requesting services, providing documents, answering questions, tracking deadlines and receiving results. Approved forms and guidance support self-service. |
| **Enterprise channels** | Outlook, Bitrix24 and 1C adapters link requests, replies and events to legal work. Routine correspondence stays in its original channel. |
| **Legal Workspace** | A Windows client where counsel can view tasks, correspondence, source passages, edits and draft replies together. |
| **Legal Desk Core** | The authoritative record for matters, related tasks, owners, service deadlines, versions, decisions and audit history. It checks permissions against source systems. |
| **Server agents** | Separate sessions for intake, execution and review. Server work can continue when the desktop client closes. |
| **Legal Copilot** | Legal skills, playbooks, templates and verification tools. Legal Overlay connects them to authorized research sources. |
| **Model gateway** | Checks each request against policy and selects a model based on the task, permitted data and budget. Provider keys stay on the server. |
| **Management dashboard** | Shows demand, workload, deadlines, returned work, bottlenecks and feedback within the viewer’s permissions. |

### Work on the lawyer’s computer

Workspace separates three conversations. A matter chat is for assigning and reviewing work. A message thread helps draft a reply to a particular email or message. A personal assistant can plan a business trip in a separate session. Its history does not automatically enter the matter.

**Local Bridge** performs authorized Word and file operations in the user’s Windows session. If the device is unavailable, the local step waits. When the lawyer returns, Workspace checks the file version against Core before resuming. The signature holder retains control of signing.

### Decisions and reviews

- **Intake** distinguishes legal requests from ordinary correspondence, collects missing information and passes accepted assignments to the **Project Manager (PM)**.
- **The PM** owns planning, assignment, completeness and rework. A simple request may need one agent. For complex work the PM can assign parts to several Junior agents and designate one to combine their findings.
- **A Junior Legal Agent** works only on tasks assigned by the PM. It chooses the method and relevant Legal Copilot skills or approved self-service knowledge. If the work needs splitting, it proposes a plan to the PM. Results return through the PM.
- **An independent reviewer** checks the specific output before release. Core tracks completion, review, approval, permission to send and actual delivery separately. Service rules may allow the PM to return approved routine information without manual sign-off on every reply. Decisions involving legal risk remain with counsel.
- **The Supervisor** runs daily checks covering all closed tasks it can access, including those with no lawyer edits. It examines exceptions and a control sample in depth, identifies successful approaches and asks counsel about ambiguous changes. An untouched draft alone does not establish quality. Critical failures can trigger an immediate investigation.
- **The Coder** receives engineering tasks from the PM. Proposed changes to code, skills or playbooks require review and approval before publication.

These roles belong to the Legal Desk design. Standalone Legal Copilot has its own [review agents](../README.en.md#independent-review-agents) and treats outputs as drafts.

## Data access by model

| Material | Permitted processing in the proposed design |
| --- | --- |
| Public material and eligible general tasks | An appropriate internal or external model, subject to company policy and user permissions. |
| Confidential information or trade secrets | An authorized internal model by default. A company can enable a separate external call for an abstract legal question independently for each category. Both settings start disabled. |
| Restricted material marked ДСП (for official use only) | Authorized internal processing only. No external model call may derive from this material, even for an abstract question. |

In the payment example, the documents and clause comparison stay inside the company. If a separate request is permitted, a lawyer or internal model could formulate the following question.

> How can the distinction between delivery and acceptance of goods affect the drafting of payment terms?

The gateway checks the question before transmission. The external model receives no files, excerpts, transaction summaries, names, amounts, chat history or replacement keys. The system applies the answer to the facts internally. If the question could reveal the deal or no permitted model is available, the step pauses. Replacing party names alone does not lift a restriction.

**Current tool behavior.** Installing Copilot or the add-in locally does not guarantee local inference. A configured engine may transmit text to its provider. Check the permitted data flows before using a real document.

## Where the records live

1. **Matters and tasks.** A matter can group several tasks. Core records relationships, status, decisions and version-specific links. The original systems retain documents and access rights.
2. **Contract lifecycle management (CLM).** A contract record connects drafts, approvals, the executed agreement, amendments, obligations and performance events. Each extracted term should link back to its source passage and version.
3. **Knowledge.** Matter files, analytical observations and approved positions remain separate. Reusable guidance has an owner, a version and a review date. A lawyer’s edit does not automatically become department policy.

Candidates for testing include Paca for task management within Core, OpenClaw for server-side execution and OpenContracts for clause extraction. Selection depends on compatibility, permissions, quality and licensing checks.

The public repositories provide standalone tools. This overview does not change the [Legal Copilot license](../LICENSE). Centralized enterprise deployment requires a separate written license.
