# Visual Pathway for Patients: Data Specification Draft

## Status And Purpose

This is the first data-model draft for the research prototype. It is based on the project discussion and is intended to make the data boundary explicit before UI and Agent implementation begins.

The prototype should use wholly synthetic, high-fidelity data. HL7 FHIR R4 is the main interoperability reference, with Finnish Base Profiles, Kanta FHIR guidance and HL7 Finland material to be checked during later integration work. FHIR does not define the project's visual pathway, generation rules or review workflow; those remain application-level concepts. The active case fixtures are application-specific JSON documents that borrow some FHIR resource names and shapes; they are not FHIR R4 Bundles and have not passed a FHIR validator.

This document describes the target concepts. For the exact field names and shapes accepted by the active 0.3 case JSON files, follow [the case fixture template](case-fixture-template.md). Older formats remain available for archived regression cases; changing the active format requires a version change.

### Standards review basis

The following official material was checked on 2026-10-31:

- [Kanta: FHIR Technology and Kanta](https://www.kanta.fi/en/system-developers/fhir-technology-and-kanta) says that HL7 CDA R2 is still commonly used for patient documents in Finland while FHIR is being introduced in national services and Kanta specifications. Kanta also describes FHIR access for prescription information and wellbeing applications, and a transition period in which current and future interfaces must coexist.
- [Finnish Base Profiles 2.0.0](https://hl7.fi/fhir/finnish-base-profiles/ImplementationGuide/hl7.fhir.fi.base) is an official HL7 Finland implementation guide based on FHIR R4. It publishes R4 and R4B packages, documents Finnish identifiers and code systems, and currently has no plan to base the guide on FHIR R5.

For resource semantics, the implementation should consult the corresponding [FHIR R4 resource definitions](https://hl7.org/fhir/R4/resourcelist.html), especially [Condition](https://hl7.org/fhir/R4/condition.html), [EpisodeOfCare](https://hl7.org/fhir/R4/episodeofcare.html), [Encounter](https://hl7.org/fhir/R4/encounter.html), [CarePlan](https://hl7.org/fhir/R4/careplan.html), [PlanDefinition](https://hl7.org/fhir/R4/plandefinition.html), [MedicationRequest](https://hl7.org/fhir/R4/medicationrequest.html), [Provenance](https://hl7.org/fhir/R4/provenance.html), [AuditEvent](https://hl7.org/fhir/R4/auditevent.html) and [Consent](https://hl7.org/fhir/R4/consent.html).

This means the model must record the profile and package version used for an integration. It must also keep CDA, HL7 v2/v3 and vendor-specific inputs behind adapters instead of assuming that every Finnish organization exposes the same FHIR resources.

### Synthetic Data Fidelity And Privacy Requirements

The active synthetic cases must meet the non-negotiable [Case Fidelity and Completeness Standard](case-fidelity-standard.md). The current set contains two full end-to-end cases and both must pass the same gates; neither may be reduced to a compact timeline. Acceptance is based on complete accounting of pathway-relevant facts from source through extraction, reviewed records and pathway evidence, not on line count or structural validation alone. The target is 100% coverage and traceability within the declared care story. Literal equivalence to all Finnish hospitals cannot be claimed without a named system and qualified comparison. The current prototype targets generic Finnish public healthcare and does not claim to reproduce one named hospital or EHR system. Every case must state its setting and workflow assumptions, such as primary care, emergency/inpatient care or specialist follow-up.

The cases must be generated from fictional scenario briefs and public clinical standards, terminology and guidance. Do not copy, lightly edit, combine or de-identify real patient records and call the result wholly synthetic. Public clinical codes and standard resource structures may be used; patient-specific facts must be invented.

For each patient, build a coherent background relevant to the care story. This may include age, language, municipality at a non-identifying level, living situation, work or study, family support, health history, conditions, allergies, medications and patient preferences. Include only details that help explain the clinical record or pathway. Check that the details agree across all encounters and do not rely on stereotypes or unnecessary personal information.

Source records should reflect the selected setting's realistic record types, care roles, terminology, chronology and transitions. Each record must contain the context appropriate to its purpose and time; major assessments and handovers cannot be represented by placeholder summaries. Every pathway-relevant fact must be accounted for in a versioned coverage ledger, mapped to evidence, and either carried into the reviewed projection/pathway or given an explicit disposition. Use clinically plausible values, units and reference ranges supported by identified sources. Preserve ordinary uncertainty, missing information, corrections and conflicts where appropriate. Distinguish when care happened, when a note was written and when the system received it. Do not invent local codes, clinical thresholds, medication instructions or hospital policies and present them as real.

Protect the synthetic boundary throughout the dataset:

- Mark the dataset, every patient, source document, clinical record and pathway as synthetic in machine-readable metadata. Keep provenance and review state in internal metadata; do not render synthetic-data labels or clinical-use notices in user-facing product screens.
- Use fictional patient, clinician and organization identities and non-production identifiers. Do not generate Finnish personal identity codes (`henkilötunnus`), real contact details, real EHR or Kanta identifiers, or internal organization identifiers.
- Use relative dates or a fixed demo timeline with the `Europe/Helsinki` timezone. Do not include exact addresses or combinations of rare facts that could point to a real person.
- Give each case a `scenarioId`, dataset version, generation method, expected clinical facts, expected pathway changes, planned uncertainties or conflicts, and a review record that says who or what reviewed it, what was checked and what remains unchecked. Never imply a clinician reviewed a case when no clinician did.
- Keep the source of each statement clear: fictional patient facts come from the scenario; general medical explanations come from cited public guidance or terminology with version, jurisdiction, language and effective period.

The prototype is an internal project tool. It does not need accounts, roles or a permission system. Internal provenance and review metadata are not patient-facing copy. Product screens should present the pathway without synthetic-data or clinical-use warning banners.

Before a case is accepted, it must pass every gate in the [Case Fidelity and Completeness Standard](case-fidelity-standard.md), including the fact coverage ledger, evidence traceability, current source checks, internal consistency, and synthetic-data checks. Structural validation is necessary but not sufficient. Automated or AI review must not be reported as clinician review. These cases support technical and workflow evaluation; by themselves they do not establish clinical accuracy, population representativeness, patient safety or compatibility with a particular Finnish hospital system. Literal identity to real records cannot be verified while the target organization, source system, and qualified comparison are unspecified.

## 1. Core Design Decisions

1. Define the project data model before selecting the final UI and Agent libraries.
2. Keep one stable `Patient` identity while preserving all historical conditions, episodes and encounters.
3. Separate the clinical concept (`Condition`) from a particular occurrence or course (`ConditionEpisode`) and from an actual contact (`Encounter`).
4. Keep planned activity separate from completed activity and from cancelled activity.
5. Preserve original records and create new versions when information is corrected or a pathway changes.
6. Store source, author, time, review state and related records for every extracted or generated item.
7. Keep general medical knowledge separate from patient-specific clinical data.
8. Treat the pathway as a derived, reviewable view that references clinical records instead of duplicating them.
9. Separate source material, AI candidate assertions, approved clinical data, pathway templates and patient pathway projections.
10. Keep clinical lifecycle, clinical verification, AI extraction confidence, review decision and demo display inclusion in separate fields.

### Data truth layers

The prototype should use five explicit layers:

| Layer | Name | Meaning |
| --- | --- | --- |
| L0 | Source / ingestion | Original note, report, upload, manual input or future EHR message, with source system, source record ID, ingestion event and content hash. |
| L1 | Candidate clinical assertions | Facts extracted or proposed by the Agent. They carry evidence spans, assertion type, confidence, uncertainty and conflicts. They are not yet clinical truth. |
| L2 | Approved clinical data | Clinician-approved, FHIR-aligned resources and revisions. These are the source records used by pathway logic. |
| L3 | Pathway template and rules | Reusable care-pathway structure, step definitions, dependencies, expected activities and versioned generation rules. |
| L4 | Patient pathway projection | A patient- or episode-specific visual instance containing nodes, edges, planned/actual state, explanations, evidence links and review history. |

The Agent may create L1 records. It must not silently promote L1 content to L2 or L4. Promotion requires a defined review decision, except for explicitly approved low-risk automation rules.

## 2. Conceptual Model

```text
Patient
  ├── Condition(s)
  │     └── ConditionEpisode(s)
  │           ├── Encounter(s)
  │           ├── ClinicalRecord(s)
  │           ├── Observation(s)
  │           ├── DiagnosticReport(s)
  │           ├── Procedure(s)
  │           ├── Medication record(s)
  │           ├── CarePlan / Goal(s)
  │           └── Pathway
  └── historical episodes and encounters
```

The relationships are many-to-many where the clinical situation requires it. One encounter may concern several conditions. One condition episode may span outpatient visits, emergency care, admission, surgery and follow-up.

### Important distinction about episodes

The project needs a logical `ConditionEpisode` concept for a particular occurrence, recurrence or course of a condition. FHIR `EpisodeOfCare` is useful for representing a period of care under an organization, but it should not automatically be assumed to cover every business meaning of a disease episode. The prototype may keep `ConditionEpisode` as an application-level relation and map it to one or more FHIR resources later.

## 3. Common Record Envelope

Every project record should carry a common set of context and audit fields. The exact implementation can be a relational schema, JSON documents or FHIR resources, but these concepts must remain available.

| Field | Required meaning |
| --- | --- |
| `id` | Stable identifier for the project record. |
| `dataOrigin` | Machine-readable origin marker; every fixture record must be marked `synthetic`. |
| `patientId` | Patient to whom the record belongs. |
| `conditionId` | Related condition when applicable. |
| `episodeId` | Related condition episode when applicable. |
| `encounterId` | Related clinical contact when applicable. |
| `resourceStatus` | Clinical or workflow lifecycle state defined for the resource type. |
| `clinicalTime` | A legacy shorthand only; concrete resources must use the appropriate planned/effective/performed period. |
| `recordedTime` | When the source record was written or received. |
| `updatedTime` | When this project representation last changed. |
| `source` | Original document, system, upload or input reference. |
| `author` | Person or system that recorded the source information. |
| `performer` | Person or organization that performed the clinical activity, when relevant. |
| `relationRefs` | Typed links to supporting, affected, conflicting, replacing or derived records. |
| `verificationStatus` | Whether the clinical assertion is confirmed, provisional, refuted or unknown. |
| `extractionConfidence` | Confidence of the extraction or normalization process, when AI was involved. |
| `reviewState` | Workflow state for human review: `unreviewed`, `needs_review`, `approved`, `rejected` or `deferred`. |
| `visibilityPolicy` | Whether the item belongs in the prototype's patient pathway view and what form to show. This is display content selection, not account access control. |
| `profileUrl`, `profileVersion` | FHIR profile and package used to validate the resource, when applicable. |
| `version` | Version or revision identifier. |

Clinical time, recorded time, updated time, verification status, extraction confidence, review state and demo display inclusion must remain separate. A report may be recorded today even though the measurement happened earlier, an AI extraction may be uncertain, and a simulated or human review may approve only a corrected field.

### Identity, terminology and integrity requirements

- A stable internal `patientId` is not enough for later integration. Keep identifier `system`, `value`, `use`, `sourceSystem`, `sourceRecordId` and organization or tenant context where available.
- Reserve a future patient identity reconciliation or merge relation. Do not merge patients from free-text similarity alone.
- Clinical concepts must use a typed coding structure: `system`, `version`, `code`, `display` and language where applicable. A display string alone is not an interoperable diagnosis, observation, medication or procedure.
- Keep local codes and normalized codes together, with a terminology mapping or `ConceptMap` reference when a conversion was made.
- Every ingestion event should have an `ingestionEventId` and a content hash or equivalent idempotency key. Reprocessing the same source must not create duplicate clinical facts or pathway nodes.
- A document-derived fact should retain a source pointer such as document ID, section, page, character span or quoted excerpt.

### Time and absence semantics

Do not compress all time information into one `clinicalTime` value. Depending on the resource, the model may need:

`plannedPeriod`, `effectivePeriod`, `performedPeriod`, `authoredOn`, `recorded`, `ingestedAt`, `updatedAt`, `validFrom` and `validTo`.

Dates should support timezone, approximate or uncertain values and an explicit missing-data reason. A planned appointment, an actual procedure, the time a note was authored and the time a result was imported are different facts.

### 3.1 Source And Candidate Assertions

The AI needs an intermediate representation between an input document and an approved FHIR-aligned resource. This prevents a plausible extraction from being treated as a confirmed clinical fact.

| Field | Meaning |
| --- | --- |
| `assertionId` | Stable candidate assertion ID. |
| `sourceDocumentId` | L0 document or ingestion event supporting the assertion. The 0.1 fixture uses `sourceDocumentIds` when there are multiple sources. |
| `sourceSpan` | Section, page, character span or quoted text. The 0.1 fixture uses `sourceSpans` as an array of exact source quotes. |
| `assertionType` | `observed`, `reported`, `planned`, `historical`, `negated`, `suspected` or `inferred`. |
| `candidateResourceType` | Intended L2 resource type, such as `Observation` or `MedicationRequest`. |
| `candidateValue` | Structured candidate value and coding. |
| `sourceStatementStatus` | Whether the source text explicitly supports the extracted statement; this is separate from whether the clinical claim is medically confirmed. |
| `extractionConfidence` | Model confidence for the extraction task. |
| `clinicalVerification` | Whether the clinical fact is confirmed, provisional, refuted or unknown. |
| `conflictSetId` | Group of assertions that cannot currently be reconciled. |
| `workflowVersion` | Extraction prompt, model and parser version; manual fixtures identify their authoring method instead. |
| `reviewOutcome` | Pending, approved, corrected, rejected or deferred. |

For manually authored synthetic fixtures, `extractionConfidence` is not applicable and must be null with a reason; do not invent a confidence score. `sourceStatementStatus` may be supported by an exact quotation even while `clinicalVerification` remains unknown. The case's `fact`, `value` and `sourceSpans` can be retained as authoring fields, but the production assertion schema must also expose a structured `candidateValue` and typed evidence links.

`extractionConfidence`, `clinicalVerification` and `reviewOutcome` answer different questions. They must not be collapsed into one `reviewState` field.

### 3.2 Conflicts And Data Quality

`needs_review` is not enough to explain why a record needs attention. The prototype should be able to group and resolve data quality issues explicitly.

| Object | Purpose |
| --- | --- |
| `ConflictSet` | Groups competing assertions or records about the same patient fact. |
| `DataQualityIssue` | Describes missing, malformed, duplicate, contradictory or out-of-date data. |
| `Resolution` | Records the chosen value, reviewer, reason, time and affected records. |

Useful relation types include `supports`, `contradicts`, `derived_from`, `replaces`, `duplicate_of`, `part_of`, `based_on`, `satisfies` and `relates_to`. A generic list of related IDs cannot carry these meanings safely.

Examples of issues that should remain visible until resolved:

- Two reports give different values for the same test and time.
- A medication is listed as active in one source and stopped in another.
- The same document is imported twice.
- A diagnosis is suspected in a note but not confirmed in the approved record.
- A planned appointment is present without evidence that it occurred.

## 4. Main Data Modules

### 4.1 Patient And Care Context

| Project object | FHIR reference | Prototype fields |
| --- | --- | --- |
| `Patient` | `Patient` | `id`, synthetic demographics and relevant care context, non-production identifiers, language, active state. |
| `Practitioner` | `Practitioner` | `id`, fictional display name, role and service context. |
| `PractitionerRole` | `PractitionerRole` | Practitioner, organization, service, specialty and period of responsibility. |
| `Organization` | `Organization` | Fictional provider or generic wellbeing services county context. |
| `HealthcareService` | `HealthcareService` | Service or unit responsible for a type of care. |
| `CareTeam` | `CareTeam` | People and roles involved in the care. |
| `Location` | `Location` | Clinic, ward, operating room or ICU location. |

Use the minimum identity data needed, but include enough clinically relevant synthetic background to make each case coherent and realistic. The prototype does not need a real identity-management model.

### 4.2 Conditions And Episodes

| Project object | FHIR reference | Prototype fields |
| --- | --- | --- |
| `Condition` | `Condition` | `id`, code, clinical status, verification status, onset, abatement, recorded date, evidence and source. |
| `ConditionEpisode` | Application-level relation; may link to `EpisodeOfCare` | `id`, `conditionId`, episode type (`new`, `recurrence`, `chronic`), start/end, previous episode, linked encounters, pathway and state. |
| `EpisodeOfCare` | `EpisodeOfCare` | Period during which a patient is under the responsibility of a care organization/team, with status and care context. |

A recurrent disease should create a new `ConditionEpisode` record. The earlier episode remains available for comparison and history. FHIR `Condition.clinicalStatus` may use recurrence/relapse semantics where appropriate, but it does not replace the episode record. FHIR `EpisodeOfCare` represents an organizational care period and is not a synonym for a disease episode.

### 4.3 Contacts And Scheduling

| Project object | FHIR reference | Prototype fields |
| --- | --- | --- |
| `Appointment` | `Appointment` | Reason, participants, start/end, location and status. |
| `Encounter` | `Encounter` | Class, type, period, reason, participants, location, admission/discharge and linked conditions. |
| `CareTransition` | `Encounter` / `Location` / application relation | Admission, transfer, discharge, ward change or ICU period. |

Emergency care, outpatient care, inpatient care, surgery and follow-up are encounter types or related clinical activities. ICU should be represented through the encounter, location and period of care rather than automatically becoming a separate top-level patient entity.

### 4.4 Requests, Tests And Results

| Project object | FHIR reference | Prototype fields |
| --- | --- | --- |
| `ServiceRequest` | `ServiceRequest` | Requested test or service, intent, status, reason, requester, performer and planned time. |
| `Observation` | `Observation` | Code, status, effective time, value, unit, reference range, interpretation and source. |
| `DiagnosticReport` | `DiagnosticReport` | Report status, type, effective time, result references, conclusion and source document. |
| `Procedure` | `Procedure` | Status, code, performed period, reason, outcome, performer and follow-up. |

Planned tests and completed results must be separate states or records. A request is not evidence that a test was completed.

### 4.5 Medication And Prescription

Medication information must be included in the pathway data model. The model should distinguish:

| Concept | Meaning | FHIR reference |
| --- | --- | --- |
| Medication identity | Product, ingredient, strength and form referenced by an order or statement. | `Medication` |
| Prescription/order | A clinician requests or changes a medication. | `MedicationRequest` |
| Dispense | A pharmacy supplies medication. | `MedicationDispense` |
| Administration | Medication is administered in a care setting. | `MedicationAdministration` |
| Medication statement | A medication the patient is reported to be taking or not taking. | `MedicationStatement` |
| Medication knowledge | General drug information and safety content. | Curated knowledge record; may reference terminology or medication resources. |

Useful prescription fields include medication or active ingredient, form, prescriber, authored date, dose, route, frequency, start/end, indication, status, change history, adherence, adverse effects, response and source. The prototype should not overwrite an earlier prescription when a dose or medication changes.

Adherence, response, adverse effects and interactions should be represented by related records where possible, rather than being free fields on `MedicationRequest`. Candidate references include `Observation`, `AdverseEvent` and `DetectedIssue`. `AllergyIntolerance` must be available for medication safety checks.

### 4.6 Treatment, Goals, Rehabilitation And Follow-up

| Project object | FHIR reference | Prototype fields |
| --- | --- | --- |
| `CarePlan` | `CarePlan` | Status, intent, period, goals, activities, responsible team and linked conditions. |
| `Goal` | `Goal` | Description, target, measure, due date, status and outcome. |
| `FollowUp` | `Appointment`, `Task`, `CarePlan` or application relation | Planned follow-up, responsible party, due time, completion state and linked pathway node. |
| `Rehabilitation` | `CarePlan` / application relation | Activity, advice, provider, planned period, completion state and supporting knowledge. |

Follow-up is a clinical activity and should be linked to an encounter, care plan or appointment rather than stored only as free text.

### 4.6.1 Knowledge And Patient Education

The knowledge base is a separate, versioned dataset. It should distinguish general guidance from a patient-specific approved plan.

| Knowledge object | Required metadata |
| --- | --- |
| `ConditionInformation` | Condition code, audience, language, jurisdiction, source, version and effective period. |
| `Guideline` | Issuing authority, recommendation strength, applicability, version, effective period and citation. |
| `TreatmentInformation` | Treatment concept, intended population, source, version and review state. |
| `MedicationInformation` | Product/ingredient, source, jurisdiction, version and safety references. |
| `RehabilitationInformation` | Activity, audience, source, language, version and applicability. |
| `PatientEducationContent` | Readability level, language, patient-visible review status, source and version. |

Knowledge entries may explain a pathway step and may be cited by the Agent. They must not be interpreted as evidence that the patient has received a treatment or that a clinician has issued an order. A patient-specific `CarePlan` or approved clinical record is needed for that claim.

### 4.7 Clinical Documents

The prototype should retain the original clinical material that the Agent reads:

- Clinical notes.
- Emergency, admission and discharge documents.
- Operation and anaesthesia records.
- Laboratory and imaging reports.
- Prescriptions and medication documents.
- Rehabilitation and follow-up documents.

FHIR references include `DocumentReference`, `Composition` and `Bundle`. A document record should include type, author, authored time, source, content reference, related episode/encounter and version.

These three resources have different roles:

- `DocumentReference` indexes or points to a document.
- `Composition` describes the structure and subject of a clinical document.
- `Bundle` packages resources for an exchange, transaction, search result or history response.

They should not be treated as interchangeable names for the same original document.

### 4.8 Provenance And Audit

Every AI-extracted or generated fact should be traceable. At minimum retain:

- Original input reference.
- Extracted value and normalized value.
- Extraction or generation time.
- Model or workflow version.
- Review state.
- Reviewer and review time.
- Original value, new value and reason for a correction.
- Pathway version affected by the change.

FHIR references include `Provenance` and `AuditEvent`. These records are essential for the prototype's human-review claim.

`Provenance` explains how a resource was created or transformed, including source entities, agents, activities, model/workflow version and time. `AuditEvent` records access, modification and security-relevant events. A provenance record is not a substitute for an access audit trail.

`ReviewRecord` is an application record for a human or simulated workflow's field-level or update-level decision, reason, affected version and review actor. It complements `Provenance`; it does not require an account-role system.

### 4.9 Tasks, Communication And Patient Input

The current clinical modules also need a small set of cross-cutting resources:

| Need | FHIR reference | Prototype use |
| --- | --- | --- |
| Executable clinical or review task | `Task` | Pending clinician review, follow-up action, correction request or pathway maintenance task. |
| Patient education or notification | `Communication` / `CommunicationRequest` | Explanation delivered to a patient, message status, intended audience and source. |
| Patient-reported form or assessment | `QuestionnaireResponse` | Optional symptoms, outcomes, patient-reported measures or feedback. |
| Data sharing and disclosure permission | `Consent` | Future integration concept; not implemented in this internal prototype. |
| Resource-level security | `meta.security` and application policy | Future integration concept; no account, role or permission system is part of this prototype. |

Consent and security are outside this prototype's implementation scope. Keep any future hospital-integration requirements documented separately from the current case and pathway display logic.

## 5. Pathway Data Model

The pathway boundary needs two different models:

1. `PathwayTemplate` is a reusable care-pathway definition with expected stages, conditions, branches, activities, patient explanations and knowledge links. It may be mapped to FHIR `PlanDefinition` and `ActivityDefinition` concepts.
2. `PatientPathwayInstance` is the patient- or episode-specific projection produced by applying a template and current approved clinical data. It is an application-level model and should reference clinical record IDs and knowledge IDs rather than copy their full contents.

`CarePlan` remains the patient's clinical plan. A pathway instance is the explanatory and visual projection of care, not a replacement for `CarePlan` or the source clinical record.

### Pathway template fields

| Field | Meaning |
| --- | --- |
| `templateId` | Stable reusable pathway definition ID. |
| `templateVersion` | Version of the definition used for generation. |
| `applicability` | Conditions, population and context for which the template may apply. |
| `triggerRules` | Conditions that create or update a pathway instance. |
| `stepDefinitions` | Expected steps, optional branches and dependencies. |
| `knowledgeReferences` | Curated explanations and guidance linked to steps. |
| `language` | Language of clinician and patient-facing content. |
| `effectivePeriod` | Period during which this template is valid. |
| `source` | Guideline, organization or approved project source. |

### Patient pathway instance fields

| Field | Meaning |
| --- | --- |
| `pathwayId` | Stable instance identifier. |
| `templateId`, `templateVersion` | Template used to create the instance. |
| `scope` | `episode`, `condition`, `patient` or `multi_episode`. |
| `patientId` | Patient represented by the pathway. |
| `episodeIds` | One or more condition episodes in scope. |
| `relatedConditionIds` | Conditions relevant to the pathway. |
| `startPeriod`, `endPeriod` | Planned and actual pathway period. |
| `status` | `draft`, `proposed`, `active`, `on_hold`, `completed`, `closed`, `cancelled`, `archived`. |
| `closureReason` | Why the instance ended, such as resolution, transfer, patient choice or death. |
| `currentStage` | Current stage or node. |
| `nodeIds` | Ordered or graph-linked pathway nodes. |
| `relationshipIds` | Dependencies and transitions between nodes. |
| `generationRunId` | Workflow run that proposed the current update. |
| `rulesVersion` | Version of deterministic generation and reconciliation rules. |
| `version` | Approved instance version. |
| `lastReconciledAt` | Last time approved clinical data was reconciled with the instance. |
| `reviewedBy` | Review actor, actor type and review time for the current version. |
| `sourceReferences` | Clinical records supporting the instance. |
| `knowledgeReferences` | Curated information linked to nodes. |
| `changeHistory` | Prior versions, patches and review decisions. |
| `visibilityPolicy` | Whether pathway content is included in the prototype's patient pathway view. It does not grant or deny account access. |

### Pathway node fields

| Field | Meaning |
| --- | --- |
| `nodeId` | Stable instance node ID that must survive updates. |
| `templateStepId` | Stable step ID from the reusable template. |
| `pathwayId` | Parent pathway instance. |
| `nodeKind` | `planned`, `actual`, `education` or `administrative`. |
| `nodeType` | Assessment, diagnosis, test, result, treatment, procedure, medication, admission, ICU, discharge, rehabilitation, follow-up or information. |
| `referenceRefs` | Typed references to one or more clinical records or activities. |
| `evidenceRelations` | `derived_from`, `supported_by`, `contradicted_by`, `replaces` or `satisfies` links. These may be stored on each node or in a pathway-level relation list keyed by `subjectNodeId`. |
| `title` | Short label. |
| `patientDescription` | Patient-readable explanation with language, source and review status. The 0.1 fixture stores these in `expectedPathway.patientFacingTexts`. |
| `plannedPeriod`, `actualPeriod` | Planned and completed timing. |
| `workflowStatus` | `proposed`, `planned`, `in_progress`, `completed`, `on_hold`, `cancelled`, `skipped`, `review_required`. |
| `verificationStatus` | Whether the represented clinical fact is confirmed, provisional, refuted or unknown. |
| `sourceReferences` | Evidence supporting the node. |
| `knowledgeReferences` | Curated explanations or guidance. The 0.1 fixture stores these at pathway level and links them to nodes. |
| `position` | Timeline or graph position. |
| `connections` | Predecessors, successors or dependencies. |
| `visibilityPolicy` | Whether and how the node appears in the prototype's patient pathway view. |

### Pathway update fields

Each generated update should be a patch against a known approved version:

`updateId`, `pathwayId`, `baseVersion`, `candidateVersion`, `generationRunId`, `operations`, `affectedNodeIds`, `evidenceRelations`, `conflictSetIds`, `reviewState`, `reviewer`, `reviewedAt` and `decisionReason`.

The update engine should reconcile against stable `templateStepId` and `nodeId` values. Rebuilding the entire graph on every input would cause node identity and history to drift.

The approved clinical records remain the source of truth. The visual pathway can be regenerated from approved records, the selected template and the approved instance version.

## 6. Lifecycle And Review States

Each resource should use an explicit lifecycle suitable for its type:

The following state dimensions are separate:

| Dimension | Question answered |
| --- | --- |
| `resourceStatus` / `workflowStatus` | What lifecycle stage is this resource or activity in? |
| `verificationStatus` | How certain or clinically confirmed is the represented fact? |
| `extractionConfidence` | How confident was the model or parser in extracting it? |
| `reviewState` | Has the proposed data or update been reviewed and what was the decision? |
| `visibilityPolicy` | Is this item included in the demo pathway view, and in what form? |

Do not interpret missing data as a negative finding. Use `unknown`, `not-done`, `entered-in-error`, `dataAbsentReason` or an equivalent explicit value where the resource supports it.

| Resource | Example states |
| --- | --- |
| `Patient` | `active`, `inactive` |
| `Condition.clinicalStatus` | FHIR status semantics such as `active`, `recurrence`, `relapse`, `inactive`, `remission` or `resolved`, where applicable. |
| `ConditionEpisode` | `planned`, `active`, `resolved`, `follow_up`, `closed`, `cancelled` |
| `Appointment` | `proposed`, `pending`, `booked`, `cancelled`, `fulfilled`, `no_show` |
| `Encounter` | `planned`, `in_progress`, `finished`, `cancelled` |
| `Procedure` | `planned`, `in_progress`, `completed`, `stopped` |
| `MedicationRequest` | `draft`, `active`, `on_hold`, `completed`, `stopped`, `cancelled` |
| `CarePlan` | `draft`, `active`, `on_hold`, `completed`, `revoked` |
| `PatientPathwayInstance` | `draft`, `proposed`, `active`, `completed`, `on_hold`, `closed`, `cancelled`, `archived` |

`closed` must be distinguishable from `completed`. Closing reasons may include resolution, transfer, patient choice or death. A death-ending pathway must not be displayed as though the condition was cured; the pathway instance and condition episode retain a closure reason, and the synthetic Patient record carries the deceased state and date when known.

AI-derived content should also carry `reviewState`:

```text
unreviewed → needs_review → approved
                         ↘ rejected
```

An approved update creates a new pathway version. A rejected update remains in the review history and does not change the approved pathway.

Every review decision should retain the review actor, time, field or operation reviewed, decision and reason. A single pathway-level approval should not hide unresolved field-level conflicts. Simulated review metadata describes the fixture workflow; it does not create application accounts or roles.

## 7. Suggested Internal JSON Shape

Keep project-only metadata outside the FHIR resource. The example below shows the separation only; its terminology values are placeholders and it is not a validated Finnish profile instance. Final integrations must use verified codes, systems and versions for the stated Finnish context:

```json
{
  "projectContext": {
    "dataOrigin": "synthetic",
    "scenarioId": "demo-diabetes-001",
    "conditionEpisodeId": "episode-diabetes-001",
    "profileUrl": "https://hl7.fi/fhir/finnish-base-profiles/ImplementationGuide/hl7.fhir.fi.base",
    "profileVersion": "2.0.0",
    "sourcePointer": { "page": 1 },
    "verificationStatus": "confirmed",
    "reviewState": "approved",
    "provenance": { "workflow": "normalization-v1", "recordedAt": "2026-10-31T09:35:00Z" }
  },
  "resource": {
    "resourceType": "Observation",
    "id": "obs-hba1c-001",
    "subject": { "reference": "Patient/p-001" },
    "encounter": { "reference": "Encounter/enc-004" },
    "status": "final",
    "code": { "coding": [{ "system": "http://loinc.org", "code": "4548-4", "display": "Hemoglobin A1c/Hemoglobin.total in Blood" }] },
    "effectiveDateTime": "2026-10-31T09:30:00Z",
    "valueQuantity": { "value": 8.2, "unit": "%", "system": "http://unitsofmeasure.org", "code": "%" }
  }
}
```

Project-only fields such as `dataOrigin`, `sourceEvidence`, `reviewState`, `codingStatus` and pathway relations must not be added as arbitrary FHIR resource properties. Use a documented FHIR extension or a separate project envelope, then run the chosen profile validator before claiming conformance. The active fixtures' `demoReviewedClinicalProjections` are accepted only by a simulated demo workflow; they are not clinician-approved clinical records and must not be sent to a FHIR endpoint as-is.

The project may use FHIR resource shapes for clinical objects and a custom schema for `ConditionEpisode`, `PathwayTemplate`, `PatientPathwayInstance`, `PathwayNode`, `PathwayUpdate` and `ReviewRecord`.

## 8. Pathway Generation And Update Rules

The update workflow should follow these rules:

1. Receive a new source document or structured update.
2. Extract facts without inventing missing values.
3. Normalize terms, units, dates and identifiers.
4. Validate required fields and detect conflicts with existing records.
5. Match the facts to the correct patient, condition, episode and encounter.
6. Determine which pathway nodes are affected.
7. Create a `PathwayUpdate` containing additions, changes, evidence and unresolved issues.
8. Present the update for clinician review.
9. On approval, create the next pathway version and record the review decision.

The update engine should be idempotent where possible: receiving the same source document twice should not create duplicate observations or nodes. New records should be additive or versioned; destructive replacement requires an explicit review decision.

## 9. FHIR And Finnish Interoperability Direction

The initial resource vocabulary for the prototype is:

`Patient`, `Condition`, `EpisodeOfCare`, `Encounter`, `Appointment`, `CareTeam`, `Practitioner`, `PractitionerRole`, `Organization`, `HealthcareService`, `Location`, `CarePlan`, `Goal`, `PlanDefinition`, `ActivityDefinition`, `ServiceRequest`, `Observation`, `DiagnosticReport`, `Procedure`, `Medication`, `MedicationRequest`, `MedicationDispense`, `MedicationAdministration`, `MedicationStatement`, `AllergyIntolerance`, `DocumentReference`, `Composition`, `Provenance`, `AuditEvent`, `Task`, `Communication`, `CommunicationRequest`, `Consent` and `QuestionnaireResponse`.

`ImagingStudy`, `Specimen`, `AdverseEvent`, `DetectedIssue`, `RelatedPerson` and `Coverage` should be added only when the selected scenario needs them. Their absence from the first vertical slice must be an explicit scope decision.

The project should initially lock the design to FHIR R4 concepts instead of mixing R4B and R5. Record the selected Finnish Base Profiles package (`hl7.fhir.fi.base#2.0.0` at the time of this review), profile URLs, terminology package versions and whether a guide is draft, CI or released. Finnish Base Profiles also has a separate SMART App Launch guide and scheduling guidance; authentication and scheduling are not solved by naming a FHIR resource alone.

Finnish Base Profiles, Kanta FHIR routes and HL7 Finland guidance should be verified before any real integration work. HL7 v2, HL7 v3/CDA and vendor APIs belong behind adapters because Finnish systems may expose different standards and capabilities.

FHIR resources provide a useful vocabulary and exchange target. They do not, by themselves, determine the project's pathway node layout, patient explanations, update algorithm or clinician review process.

### Adapter input contract

Every future adapter, including the current manual-input adapter, should produce the same L0 envelope:

| Field | Meaning |
| --- | --- |
| `sourceSystem` | `manual`, `FHIR`, `HL7v2`, `CDA`, vendor API or another explicit source. |
| `sourceSystemVersion` | Version of the source system or interface, when known. |
| `sourceRecordId` | Identifier in the source system. |
| `sourceProfile` | FHIR profile, CDA template, message profile or vendor schema. |
| `payloadType` | Note, document, FHIR resource, HL7 message, image report or other type. |
| `payload` | Original content or a secure reference to it. |
| `receivedAt` | Time received by the prototype. |
| `ingestionEventId` | Unique import event ID. |
| `contentHash` | Idempotency and duplicate detection key. |
| `patientMatch` | Patient identity match result and review state. |

This contract lets the prototype simulate future EHR messages without pretending that manual text input is already a FHIR integration.

## 10. Prototype Implementation Levels

### Level 1: Required

L0 source records, L1 candidate assertions, `Patient`, `Condition`, `ConditionEpisode`, `Encounter`, `CarePlan`, `PathwayTemplate`, `PatientPathwayInstance`, `PathwayNode`, typed evidence relations, review state and version history.

### Level 2: Select For The Chosen Scenario

`Appointment`, `Procedure`, `MedicationRequest`, `ServiceRequest`, `Observation`, `DiagnosticReport`, discharge document and linked knowledge entries.

### Level 3: Defer

Detailed ICU nursing records, complete pharmacy workflows, billing, real Kanta access, real EHR integration and complex production authorization.

The exact Level 2 resources should follow the representative disease pathway selected for the prototype.

### 10.1 Scenario Matrix For The First Vertical Slice

The data model should be tested against scenarios that expose its boundaries:

| Scenario | What the model must prove |
| --- | --- |
| New suspected diagnosis | Suspected assertion remains provisional and does not become an approved diagnosis automatically. |
| Diagnosis refined or confirmed | A new assertion and review decision update affected nodes while preserving earlier history. |
| Recurrence of the same condition | A new `ConditionEpisode` is created and linked to the previous episode. |
| Two simultaneous conditions | One encounter may link to multiple conditions and the pathway scope can remain explicit. |
| Abnormal test result | `ServiceRequest`, `Observation` and `DiagnosticReport` remain distinct and the node points to evidence. |
| Medication started, changed or stopped | Order, dispense, administration and patient statement are not conflated. |
| Conflicting medication sources | A `ConflictSet` and `DetectedIssue` or equivalent review item are created. |
| Duplicate source import | Content hash and ingestion event prevent duplicate facts and nodes. |
| Cancelled or missed appointment | Planned activity is retained with its final lifecycle state. |
| Admission, transfer, ICU and discharge | Encounter, `partOf`, hospitalization details and location periods explain the care transition. |
| Patient-facing explanation | Only approved, patient-visible content with a current knowledge citation is displayed. |

### 10.2 Recommended Synthetic Patient Set

Use two separate fictional patients. Both active cases must be complete, full-fidelity cases and run through the same technical flow: source input, candidate extraction, review, approved demo data, pathway generation or update, and a saved patient-facing pathway. The number of records differs naturally with the clinical story; neither case receives a compact-case exception. All readable case data, pathway text and linked knowledge summaries are in English. Keep a patient's actual preferred language and each source page's original language in standardized metadata.

| Active case | Intended synthetic course | What the prototype must demonstrate |
| --- | --- | --- |
| A. Adult influenza | An adult contacts Finnish public care during an influenza season, receives a documented assessment and any justified respiratory test, follows a clinician-recorded treatment and home-care plan, then has a documented follow-up/outcome. The chosen care setting and why testing is useful must be supported by the case records and the cited Finnish guidance. | Keep suspected and confirmed diagnoses distinct; keep test order, specimen collection and result separate; show only the clinician-recorded treatment decision; attach stable influenza information and safety-net instructions; close only after the record supports recovery or another outcome. |
| B. Long-term type 1 diabetes with diabetic-foot debridement | An adult with established type 1 diabetes continues routine care, then develops a foot wound with documented assessment and infection/circulation findings. The recorded care course includes a justified surgical debridement, recovery, discharge, wound follow-up and ongoing diabetes management. | Keep diabetes as an ongoing condition while the foot problem has its own linked episode; show how the wound was assessed, why and where debridement was performed, what happened afterward, and the next wound/diabetes care steps. Do not infer ischemia, osteomyelitis, cultures, amputation or medication changes without source records. |

These are synthetic data fixtures, not clinical protocols or treatment recommendations. Follow the fidelity, provenance and privacy requirements in the section above and the mandatory coverage ledger in the Case Fidelity and Completeness Standard. Do not invent test thresholds, medication names, doses or procedure indications as project rules. Clinical details must be checked against identified authoritative sources, and qualified clinical review remains required before a case can be called clinically validated.

### 10.3 Starting Sources For The Active Cases

Use sources according to their role; do not treat an interoperability standard as a clinical guideline:

| Source | Use in the cases |
| --- | --- |
| [Health Library (Terveyskirjasto): influenza](https://www.terveyskirjasto.fi/dlk00570) | Finnish-language patient information for symptom course, when to seek care, supportive care and recovery. Keep the case summary in English and verify the page's current revision date when finalizing. |
| [Finnish Institute for Health and Welfare (THL): influenza guidance for professionals](https://thl.fi/ohjeita-ammattilaisille/influenssarokote/influenssa) | Finnish professional information for influenza testing, risk groups and public-care context; cite only the points used in the selected case. |
| [Current Care Guidelines (Käypä hoito): insulin-deficiency diabetes](https://www.kaypahoito.fi/hoi50116) | Finnish clinical guidance for the type 1 diabetes background and ongoing care. Verify the current revision and the specific statements used. |
| [Current Care Guidelines (Käypä hoito): diabetes-related foot problems](https://www.kaypahoito.fi/hoi50079) | Finnish clinical guidance for foot-risk assessment, wound/infection assessment, circulation, debridement, off-loading and follow-up. A debridement decision must be supported by the fictional clinician's record, not inferred from the guideline. |
| [IWGDF 2023 Guidelines](https://iwgdfguidelines.org/guidelines-2023/) | International supporting guidance on foot infection, peripheral artery disease and off-loading; use as a supplement to Finnish sources and identify the exact guideline version. |
| [Kanta Code Service](https://koodistopalvelu.kanta.fi/codeserver/pages/classification-list-page.xhtml) | Verify Finnish diagnosis classifications and value sets before fixing diagnosis or local observation codes in a fixture. |
| [Fimea medicine search](https://www.fimea.fi/laakehaut_ja_luettelot/laakehaku) | Verify Finnish medicinal products and product details. It does not decide which medicine is right for a synthetic patient. |
| [FHIR R4](https://hl7.org/fhir/R4/) and [Finnish Base Profiles](https://fhir.fi/finnish-base-profiles/) | Resource structure and Finnish interoperability profiles. Record the exact package/profile version selected. These sources do not determine the clinical pathway. |

Do not freeze diagnosis, laboratory or medication codes until their code system, version, display and units have been checked against the applicable authoritative source. Keep clinical review status pending until a qualified reviewer has checked the completed case.

For both active pathways, define the steps, branch rules, linked patient information, expected updates and review outcomes to the same completeness standard. Their source-to-pathway coverage and review depth must be equal even though their care courses differ.

Do not create a new `ConditionEpisode` for every routine chronic-care encounter. The continuing condition and its long-term care context can remain active while each appointment, result, medication reconciliation and care-plan revision is recorded separately. Create a distinct episode only when the clinical model represents a meaningfully separate occurrence or course, such as a separately recorded acute complication.

Regular dialysis is a useful later extension if the project needs to test repeated scheduled treatments, missed sessions, access procedures and high-frequency monitoring. It is outside the current two-case scope.

Each case should include, at minimum:

1. A stable synthetic `Patient` and one or more `ConditionEpisode` records.
2. Three or more time-ordered source inputs that trigger separate normalization/update runs.
3. Source text or report fixtures, with source pointers and ingestion identifiers.
4. Candidate assertions, including at least one uncertain or corrected assertion.
5. Approved clinical records and typed links to their evidence.
6. A pathway template or selected template version, patient pathway instance and at least two saved versions.
7. A proposed update that the reviewer edits, approves or rejects.
8. Expected outputs and known conflicts documented in a scenario sheet.

Keep cross-cutting edge cases such as duplicate import, no-show and conflicting medication sources as replayable events applied to these fixtures, rather than inventing a new patient for every edge case.

## 11. Open Data Decisions

- Which qualified clinical reviewers will assess case-specific plausibility for both active full-fidelity fixtures, and when can that review occur?
- Is `ConditionEpisode` represented only as an application relation, or also as a project resource with a formal FHIR mapping?
- Which fields are required for a record to become eligible for pathway generation?
- Which terminology systems and code sets will be used for diagnoses, observations, medications and procedures?
- How should simultaneous conditions appear in one patient view?
- Which clinical facts may be proposed automatically, and which always require review?
- Which patient-facing fields can be shown without exposing clinician-only detail?
- Which knowledge sources and versions will be accepted in the first release?
- Which fields and node types are clinician-only, patient-visible or redacted?
- What is the minimum evidence threshold for a candidate assertion to appear in a proposed pathway update?
- Which reviews are field-level, record-level or pathway-level, and which unresolved issues block approval?

## 12. Current Fixture Status And Remaining Checks

The active fixture set is two cases: adult influenza and long-term type 1 diabetes with a diabetic-foot debridement episode. Both remain drafts until they pass the Case Fidelity and Completeness Standard. Their source records, nested instructions, pathway text, patient explanations, review notes, clinical-source summaries and test expectations are in English. The actual patient and cited-source languages remain in standardized metadata; `en-FI` means English demo content for a Finnish care setting. Earlier pneumonia, colorectal cancer, myocardial infarction and type 2 diabetes fixtures are historical drafts, not active cases.

- The influenza case must support its test decision, diagnosis status, treatment choice, patient instructions, follow-up and outcome from its source records.
- The type 1 diabetes case must preserve chronic diabetes care while separately tracking the foot wound, pre-procedure assessment, recorded debridement, recovery, discharge and wound follow-up.

The validator, replay harness and event-scoped FHIR R4 exporter check structure, provenance, event ordering and data boundaries. These checks do not establish clinical validation, authoritative Finnish code bindings, local hospital record style or conformance to Finnish Base Profiles. Keep unsupported details unknown rather than filling them in to make a fixture appear complete.

The 2026-11-09 source-reading pass repaired missing medication and perioperative records, duplicate diagnoses/procedures/appointments, unsupported clock times, unfinished short-term treatment states and facts lost between source and projection. Both cases now use the shared versioned knowledge-source catalog. The [review record](two-case-data-review.md) distinguishes these completed corrections from remaining acceptance blockers and links the independent FHIR R4 base-model report.

The selected prototype adapter preserves source clinical names and units as text, without asserting unverified diagnosis/procedure codes, local laboratory bindings or local reference-range interpretation. This representation is supported by FHIR R4; a named hospital's coded interface remains separate integration work. Catalog 0.2 implements fixed original-publisher links, with the original language shown. A local English full-text mode is not required for that source-link feature. Case-specific treatment suitability, including antiviral and antimicrobial decisions, remains subject to qualified clinical verification; AI review and passing technical checks do not establish that verification. Any later code mapping, translated article or hospital profile must record its own source, version and review.

## 13. Data Model Acceptance Criteria

The [update and data-readiness contract](pathway-updates-and-data-readiness.md) makes incremental arrivals, historical import and corrections concrete. The [supplemental lifecycle packages](lifecycle-fixture-format.md) now cover source revisions, booking/order lifecycles and cross-provider identity, with an implemented source-state audit and separate patient-view expectations. The generator still needs to produce and compare actual patient output; source-state checks alone do not demonstrate those behaviours.

The model is ready for implementation only when it can demonstrate all of the following with synthetic data:

- Every approved fact can be traced to one or more source spans and a review decision.
- Candidate facts, approved facts, pathway template steps and patient pathway nodes remain distinguishable.
- Reprocessing the same input is idempotent.
- A diagnosis refinement, recurrence and medication conflict produce explainable incremental changes.
- A resolved episode and a death-ending episode close differently; death is recorded explicitly and is never represented as cure or inferred from missing follow-up.
- A chronic condition can remain active through periods of stability and repeated follow-up without creating a new `ConditionEpisode` for every encounter.
- A pathway node keeps its identity across updates and records its evidence and history.
- Planned, actual, cancelled, unknown and entered-in-error states are not conflated.
- Clinical status, verification status, extraction confidence, review decision and patient-view inclusion are independently queryable.
- General knowledge is cited with authority, version, jurisdiction, language and effective period.
- Patient-facing output excludes clinician-only or unresolved content according to an explicit policy.
- The model can be mapped to FHIR R4 resources without claiming that the custom pathway objects are native FHIR resources.
