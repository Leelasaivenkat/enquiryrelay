# EnquiryRelay

**Actual workflow video:** [Watch the captioned terminal walkthrough (MP4)](docs/project-walkthrough.mp4) — Actual inquiry intake, approved local draft, manual send-status tracking, follow-up and close. Recorded local interaction with synthetic data; no narration.

**Turn inbound enquiries into a clear, human-approved follow-up queue — offline.**

A practical single-operator desk for small teams, independent consultants, or local service businesses who receive enquiries through several channels but don't want to lose them in spreadsheets or send unreviewed messages. Capture inquiries, route them using transparent rules, review generated drafts, approve exact revisions, and let a local worker prepare the draft at the chosen time. Record a manual send to schedule an internal follow-up; nothing is sent by EnquiryRelay.

![EnquiryRelay workflow illustration — calculated fictional sample counts](docs/workflow.svg)

[Static overview preview](docs/overview.html) · [Static review preview](docs/review.html) (generated from the actual server HTML, not screenshots; download and open locally for styled previews).

## 90-second start

Requires **Python 3.10+** (standard library only). Download or clone this repository, open a Terminal in its directory, then:

```sh
python3 -m enquiryrelay sample
python3 -m enquiryrelay serve
```

On Windows, use `py -3` in place of `python3`. Open **http://127.0.0.1:8765/**. No sign-up, Docker, package installation, service API key, or external network connection is required.

1. Load the six fictional sample enquiries. Notice that two are blocked (one lacks permission, one explicitly opted out).
2. Open a review item. Read original inquiry and routing rationale; edit the subject/body if needed.
3. Confirm the exact current reply and approve. Choose an optional UTC time. The background worker (every 5 seconds while the server runs) prepares a local draft when due. Refresh the browser or use **Process due work**.
4. Download the approved unsent `.eml` file. Open it in an email client that supports draft messages, and inspect it yourself. The app never sends the email.
5. Only after independently sending it, use **Record manual send**. The app schedules an internal follow-up in 1–30 days. Close resolved enquiries to cancel pending work.

[Open the read-only draft review snapshot](docs/review.html).

## Why this project?

Official [Zapier customer-inquiry templates](https://zapier.com/automation/customer-automation/customer-inquiries) illustrate the ongoing need to route, categorize and track enquiries; [HubSpot form automation](https://knowledge.hubspot.com/forms/form-automations) supports follow-up actions and tasks after form submission. These are evidence that workflow automation is a real use case, not evidence of adoption for this specific project. [n8n](https://docs.n8n.io/) offers flexible, privacy-focused self-hosting with broad integrations. EnquiryRelay intentionally solves a narrower job: an offline, single-operator, permission-aware queue requiring only Python, with an exact preview and no outbound execution.

| Tool | Scope | Where EnquiryRelay differs |
|---|---|---|
| Zapier | Connects many forms, CRMs and messaging channels | No account, provider integrations or sends |
| HubSpot forms | CRM-based forms, contacts and automated follow-up workflows | CSV/manual intake, not a CRM or hosted form |
| n8n | General-purpose workflow engine, self-hostable | Narrow, zero-dependency workflow and human gate |

## Architecture

```
CSV or local form
       |
Validation + deduplication
       |
SQLite: enquiry + deterministic route + draft revision
       |
Operator review / permission check / exact approval digest
       |
Durable scheduled queue
       |
Transactional local outbox (EML download; no send)
       |
Operator records manual send -> internal reminder or close
```

* Inbound event identity uses source + external ID and a normalized payload fingerprint. Identical replays skip; an event ID that changed payload or conflicting IDs on identical content rejects rather than overwrites.
* Batch intake validates up to 1,000 rows / 2 MB, all-or-nothing. Routing uses transparent keyword rules; multiple matches and no match stay in manual review.
* Draft revision and SHA-256 digest cover inquiry ID, revision, recipient, subject and body. Edits cancel old jobs and invalidate approval. Approval is **only** for local preparation.
* Worker selects due pending jobs in a SQLite write transaction and uses savepoints. The outbox record and stage change commit together; concurrent worker invocations cannot produce duplicate local artifacts. Retries use one- and two-minute delay, then mark failed. A fresh reviewed draft can requeue a failed preparation.
* Marking manually sent creates an internal reminder; it is a record of the operator's action, not verified email delivery. Close cancels pending work.
* Audit records and status counts are persistent. Spreadsheet CSV exports neutralize formula-like values; exported contact records are still private.

## CSV intake

```csv
source,external_id,name,email,message,reply_permission
web,web-001,Maya Example,maya@example.com,Could you share pricing?,yes
```

Use the actual inbound source event ID when available. If absent, exact payload replay is deduplicated. The app cannot infer reply permission, so set `yes` only for a genuine inbound request where a reply is appropriate. This is not marketing consent. A simple explicit opt-out rule blocks approval, but it cannot detect every phrase or language. Review all messages. Do not supply passwords, card details, or private information that is unnecessary.

## CLI

Run commands with `python3 -m enquiryrelay`; use `--db path/to/relay.sqlite3` **before** the subcommand for a separate database.

```sh
python3 -m enquiryrelay import enquiryrelay/sample.csv
python3 -m enquiryrelay list
python3 -m enquiryrelay view 1
python3 -m enquiryrelay digest
python3 -m enquiryrelay export --output inquiries.csv
```

The view output includes an approval digest. After personally reviewing the current revision, replace DIGEST with its actual value:

```sh
python3 -m enquiryrelay approve 1 --revision 1 --digest DIGEST --confirm-local-only
python3 -m enquiryrelay tick
python3 -m enquiryrelay draft 1 --output approved-draft.eml
# Only if you personally sent it outside this tool:
python3 -m enquiryrelay sent 1 --revision 1 --days 2 --confirm-manually-sent
python3 -m enquiryrelay close 1 --revision 1 --confirm
```

`approve` accepts `--due 2027-01-01T09:00:00Z`. Time must include a zone; UTC is used internally. If the local server is not running, run `tick` manually or in your OS scheduler to process due jobs. Offline periods do not lose jobs. Output filenames cannot overwrite existing files.

## Security and limitations

This is a local, single-user utility; **do not expose its HTTP server to other devices or the internet**. The server binds to 127.0.0.1, validates Host and Origin, token-checks mutations, escapes user input, and uses SQLite parameterized queries and a restrictive content-security policy. It has no user authentication, encryption-at-rest, production multiuser controls, provider integration, external delivery, webhook or WhatsApp connector. Its default local SQLite database contains sensitive enquiry data; protect it with OS access controls, encrypted storage and appropriate retention. Backup the database with the app stopped (SQLite WAL sidecar may contain recent writes). The CLI creates restrictive files on POSIX where possible; it cannot enforce permissions on every OS. Data export and EML downloads are deliberate local actions. The deterministic templates are not an LLM or an assertion about service prices or availability.

Synthetic examples are fictional. No customer deployments, benchmarks, external user adoption, or money saved are claimed. This is an AI-assisted portfolio project with explicit human review in the workflow; it is not work for a former employer.

## Verify it yourself

```sh
python3 -m unittest discover -s tests -v
```

The tests cover ingestion, malformed CSV, all-or-nothing validation, duplicates, multi-intent review, opt-out, no permission, exact approval, stale revisions, no outbox before approval, future scheduling, restart, concurrent ticks/intake, rollback/retry, deduplicated local EML, manual follow-up, closing, CSV formula protection, HTTP workflow and CSRF/Host/Origin checks. See `docs/verification.md` for actual verified results and test environment.

MIT license. No third-party runtime dependencies. Contributions that keep local-only safety intact are welcome.
