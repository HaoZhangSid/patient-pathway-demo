# Case Fixture Template 0.3

Use this guide when creating or reviewing an active case under `data/synthetic/`. The current active fixture format is 0.3. It is project-specific JSON that borrows FHIR resource names and shapes; it is not a FHIR Bundle and does not claim FHIR conformance. Version 0.2 added a required external fact coverage ledger. Version 0.3 adds patient-view expectations for each received update and field-level sources for clinical projections that combine documents. Older formats remain readable for archived regression cases.

Every case must pass the [Case Fidelity and Completeness Standard](case-fidelity-standard.md). The current validator does not enforce all of that standard, so a passing validator result alone never means a case is accepted. A versioned fact coverage ledger is required for acceptance; if represented in the fixture JSON, add it through an explicit fixture-format version change.

## Required top-level sections

| Section | Shape | Purpose |
| --- | --- | --- |
| `fixtureFormatVersion` | string | Active cases must be `0.3`. |
| `internalMetadata` | object | Internal format and review notes, including `coverageLedgerPath`. Do not render it in the patient pathway. |
| `dataset` | object | Scenario ID, version, origin, setting, locale and review state. |
| `patient` | object | One fictional patient with stable ID and relevant background. |
| `scenario` | object | Short description of the chosen course and its assumptions. |
| `conditionEpisode` | object | One occurrence or continuing course, with start/end status and links. |
| `condition` | object | Condition identity and its verification/status history. |
| `encounters` | array | Time-ordered care contacts. |
| `sourceRecords` | array | Original fictional notes, reports and orders used as inputs. |
| `inputEvents` | array | Ordered delivery events with separately authored extraction expectations. Candidate assertions are comparison data, not raw-extractor inputs. |
| `demoReviewedClinicalProjections` | array | Structured records after the fixture's simulated review steps. |
| `pathwayTemplate` | object | Reusable steps, rules and links to general clinical information. |
| `expectedPathway` | object | Final and per-event patient-view expectations for evaluation only. Never provide them to the pathway generator. |
| `expectedDemoReviewOutcomes` | array | Expected review decisions and pathway changes for evaluation only. Never provide it as generator input. |
| `demoReviewOutcomesAreNotClinicalValidation` | boolean | Must be `true`; the fixture's simulated review is not clinical validation. |
| `workflowReviewTrail` | array | Simulated review decisions and the pathway version each decision produced. |
| `knownDataQualityIssues` | array | Clinical, coding or terminology questions that remain open or are documented. |
| `replayTests` | array | Events and expected behavior used for replay-based checks. |
| `clinicalSources` | array | General guidance or terminology references, with their version and context. |
| `reviewChecklist` | object | What has and has not been checked for this fixture. |

No case may be labeled `compact` or treated as an exception to the shared coverage standard. The number of records and nodes may differ naturally, but every pathway-relevant source fact must have an explicit disposition in the coverage ledger. A major clinical assessment, treatment decision, discharge, or outcome must not be reduced to a one-line placeholder.

## Fact coverage ledger

Each active fixture points from `internalMetadata.coverageLedgerPath` to a versioned JSON ledger under `data/synthetic/coverage/`. The ledger has one entry for every source record and one row for each pathway-relevant atomic fact. Each fact row records an exact source quote, assertion IDs, accepted projection IDs and pathway node IDs, or a specific reason it was not projected. It also records unresolved issues and the review type. Every source record, including one with no pathway-relevant fact, must appear in the ledger. Format 0.3 checks that a listed assertion and projection really reference that source, that each projection names the fact's assertion, and that no clinical projection is omitted from the ledger. This is evidence-link checking, not proof that the fact inventory is exhaustive.

## Patient view at each update

Every `expectedPathway.savedVersions[]` entry has a `patientView` with `asOf` equal to its input event's `receivedAt`, a plain-English `currentStage`, `nextActions`, and `nodes`. Each node includes its ID, title, status, text, exact `sourceReferences`, optional `referenceRefs`, and known planned/actual periods. Each next action has text and supporting sources. The displayed statuses must agree with the version's `nodeStates`.

An arranged action appears while planned; its completion text appears only after the completion record arrives. Source timestamps alone do not establish availability: the source must have been delivered by the current or an earlier input event. Empty `referenceRefs` are allowed when a documented arrangement has no structured appointment resource. Do not borrow a future encounter to fill the gap. Preserve date-only clinical times rather than inventing minutes.

`validate_patient_views.py` checks these boundaries against cumulative exported resources. It does not check natural-language meaning, generate the views, or establish clinical validity. Independent reading of the source and snapshot text remains necessary.

For a multi-document clinical projection, bind static clinical fields through `fieldSources`, mapping JSON Pointer paths (for example `/description`) to source-document IDs. Fields that change over time use `fieldHistory` entries with `value`, `effectiveAt` and `sourceDocumentIds`. Existing status/code histories retain their own sources. All clinical leaves need coverage; do not map an entire array to an early document when later entries came from later documents. Unknown required fields fail export instead of being filled from a future source. Event-specific provenance IDs preserve the evidence trail across updates.

## Separate input from expected answers

The default replay input is explicitly labelled `source_extraction`. It contains only the delivered raw `sourceRecords`, the patient identifier and event delivery metadata. It excludes authored `candidateAssertions`, reviewed clinical projections, review decisions, patient-view expectations and the case-specific `pathwayTemplate`. A template selected using the case's eventual diagnosis can otherwise reveal information not yet supported at the first contact. Source-document authoring notes are also omitted. Source content and source provenance remain intact.

Expected review outcomes belong in `expectedDemoReviewOutcomes`, keyed by `eventId`. The replay report keeps authored assertion IDs under `expectedComparison`, outside the constructed input. The input builder recursively rejects recognized evaluation-answer fields even if nested inside a source record. It never returns a contaminated source-extraction payload.

A separate downstream pathway-assembly test may deliberately start with fixed extracted or reviewed facts and a selected template. Such a test must be explicitly labelled as assembly-only, keep expected pathway results separate, and must not be reported as extraction from original documents or an end-to-end generator result. The current replay command implements only the source-input audit, not that assembly stage.

`inputEvents` should be in `receivedAt` order. Each event identifies its source records; authored candidate assertions are kept alongside it as extraction-comparison data. Candidate assertions are proposals, not approved clinical facts. Keep these concepts separate:

- `sourceStatementStatus` describes what the source text says or whether it is uncertain.
- `clinicalVerification` describes whether the clinical fact has been confirmed in the record.
- `reviewOutcome` describes what the workflow did with the candidate assertion.
- `workflowStatus` on a pathway node describes whether the activity is planned, active, completed, cancelled or otherwise in progress.

For manually authored assertions, set `extractionConfidence` to `null` and explain why in `extractionConfidenceReason`; do not invent a model confidence score when no extraction model ran.

## Language

Write all human-readable case content in English, including nested fields such as medication frequency text, source-record content, titles, summaries, labels, review notes and test expectations. Set source-record, pathway-template, patient-facing-text and knowledge-display language to `en`. Keep a patient's actual preferred language and a cited source's original language accurate in standardized language-code fields; for example, `fi-FI` may be accompanied by the English display text `Finnish`. In `clinicalSources`, `language` describes the linked page's original language and `displayLanguage` describes the English title, publisher display and notes in the fixture. In knowledge references, `displayLanguage` describes the English text shown in the fixture, while `sourceLanguage` describes the linked source itself. Preserve official names, product names, standard codes and URLs when changing them would damage identity or traceability; use the English `publisherDisplay` for people-facing source attribution and explain unfamiliar names in English when needed.

## Evidence and references

Keep each original source's exact text in `sourceRecords[].content`. Compute `contentHash` as the lowercase SHA-256 hex digest of that exact UTF-8 string. Every candidate `sourceSpan` must name an existing source document and quote text found exactly in its content. Structured source evidence throughout the fixture must resolve to a source record and any accompanying quote must match that record.

IDs must be non-empty and unique within their collection. References between input events, source records, projections, template steps, pathway nodes, evidence relations, knowledge entries, reviews and saved pathway versions must resolve. Use typed references such as `Observation/id` where a resource type matters.

## Time and status

Use ISO dates for date-only values. Date-times must include an explicit UTC offset; use the stated `Europe/Helsinki` context for the Finnish care timeline. Preserve the difference between when care happened, when a note was authored and when the system received it. Record planned and actual periods separately. If a planned or actual time is unknown, leave it unknown and state that in the corresponding status field instead of filling it with a nearby event time.

Do not close an episode as resolved without documented resolution evidence. A recorded death is a distinct outcome and must not be inferred from missing follow-up. Keep a simulated review actor clearly identified as `simulated_demo_workflow`; do not imply that a real clinician reviewed the case.

## Errors and reminders

Run the checkers from the repository root:

```powershell
python scripts/validate_fixtures.py
python scripts/validate_patient_views.py
python scripts/replay_fixtures.py
python scripts/export_fhir_fixtures.py
python scripts/validate_knowledge_catalog.py
python -m unittest discover -s tests -v
```

The checker fails on malformed required structure, duplicate IDs, a source hash or quote mismatch, unresolved internal references, invalid time ordering or missing time-zone offsets, and misleading review metadata. A known clinical, code-set, unit or terminology question belongs in `knownDataQualityIssues`. Unresolved items are printed as `BLOCKER`; a source-supported unknown that does not change the declared pathway can be recorded as `documented_not_error` and printed as `NOTE`. `STRUCTURE PASS` does not mean case acceptance. The command's exit code concerns structural checks only; acceptance is reported separately. A passing file check does not prove clinical correctness or FHIR conformance.

Under the Case Fidelity and Completeness Standard, an unresolved issue that could change patient-facing information or pathway behavior blocks acceptance.

The replay command processes `inputEvents` in `receivedAt` order and audits the source-only payload that a future extractor would receive. It reports expected review outcomes and authored assertion IDs separately, counts repeated source content hashes, and marks pathway generation as skipped until the generator exists. Content hashes describe equal content, not robust cross-provider record identity. A synthetic replay event such as a duplicate import may be declared in `replayTests` without being added to `inputEvents`.

A replay declaration with `completeTimeline: true` must give `eventIds` containing every actual input event exactly once in received-time order, including inserted events whose IDs do not follow numeric order. The checker rejects missing, duplicated or reordered entries. A partial scenario may omit that flag; it must not claim to cover the whole timeline. Passing the declaration check does not execute the generator.

The archived type 2 diabetes fixture remains useful for duplicate-import regression tests. In that test, `noOp` means no new clinical observation or pathway node; an audit-only version is not a clinical change. It is not an active patient case.

## Export and knowledge boundaries

The FHIR exporter selects facts by received source evidence, not by the fixture's final state. A diagnosis must retain its earlier provisional name and status until the confirming source arrives. A test order, sample collection, final report, clinician result review and patient message are separate events. System ingestion time does not establish specimen arrival or patient receipt of a message. A recommendation is not proof that the patient performed the recommended action.

The maintained knowledge catalog fixes each knowledge ID, source URL, original language and entry version. Case references must match catalog 0.2. The selected content mode publishes original-source links; English labels identify the links and the source language stays accurate. Locally hosted or translated English articles are a separate content mode. Their absence does not block the selected source-link feature. Ordinary pathway generation may select these fixed entries but must not rewrite medical content.

The selected clinical adapter preserves source names and units through `CodeableConcept.text`. It emits no unverified diagnosis, procedure or local laboratory codes and performs no unsupported local reference-range interpretation. FHIR R4 supports text-only concepts; this does not establish Finnish profile conformance or hospital integration. A later coded adapter needs its own verified mappings and profile validation.

When completing an authored fictional case, distinguish an authoring revision from recovery of a real missing record. Dataset 0.2 explicitly records the original fictional additions in internal metadata. A newly designed prescription or measurement must have its own source text, evidence links, ledger coverage and time-correct patient view. It must not be described as an observed real fact or clinically validated merely because it passes the checker.

`visibilityPolicy` and similar fields describe which content appears in the prototype's demo pathway. They are not an account, role or permission system; this prototype does not implement one.
