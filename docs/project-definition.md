# Visual Pathway for Patients: Project Definition

## Document Purpose

This document consolidates the useful decisions and open questions from the project discussion. It separates the original project requirements from proposed design choices so that later implementation decisions can be reviewed against the project scope.

The detailed field and FHIR mapping draft is in [Data Specification](data-specification.md).

The active implementation milestone is [generic generation stage 1](generic-generation-stage-1.md). Existing source ingestion, review and patient views are retained while common medical activities, patient-readable expressions and knowledge matching are generalized.

## 1. Project In One Sentence

Build a clinician-facing prototype that receives ordinary clinical records and diagnosis updates, converts them into structured and traceable information, generates or updates a visual patient pathway, and presents approved pathway information in a form that patients can understand.

The prototype is intended to model generic Finnish public healthcare, not one named hospital or EHR system. It should be designed so that future adapters could connect different hospital EHR systems, but it does not need to integrate with real EHRs now.

## 2. Problem Being Addressed

Patients often cannot see what will happen next during diagnosis and treatment. Relevant guidance, condition descriptions, treatment explanations and rehabilitation information are spread across different sources and are difficult to connect to the patient's current situation.

Clinicians already create or receive the information needed to describe the pathway. The project investigates whether that information can be transformed into a visual, understandable and continuously updated pathway without requiring clinicians to create a second parallel record.

## 3. Goals And Their Meaning

### Goal 1: Generate a visual pathway from records and diagnosis data

The source data comes from the clinical workflow: patient records, clinical notes, reports, diagnosis updates and care progress. The system should do the pathway construction automatically after receiving this data. A clinician should review the result rather than draw every pathway node manually.

### Goal 2: Update the pathway as care progresses

When a diagnosis is refined, a new report arrives or treatment advances, the system should identify the affected pathway steps and propose an incremental update. Existing history must remain traceable.

### Goal 3: Attach relevant information to pathway steps

The pathway should link approved or curated information such as guidelines, condition descriptions, treatment information and rehabilitation advice to the corresponding step. The purpose is to help patients understand what is happening and why.

### Goal 4: Build a pathway generator prototype

The prototype should demonstrate the complete loop with high-fidelity fictional data modeled on a clearly stated Finnish public healthcare setting: clinical input, structured extraction, pathway generation, dynamic update and human review. The patient identities and patient-specific facts must be invented, not copied or adapted from real patient records.

## 4. Primary Users And Responsibilities

### Clinician

- Continues to work with the ordinary clinical record workflow.
- Supplies or triggers new clinical input in the prototype.
- Reviews proposed structured facts and pathway changes.
- Corrects, approves or rejects proposed updates.

### Pathway system

- Stores the source material and its provenance.
- Extracts and normalizes facts from unstructured input.
- Groups source-recorded medical activities and their relationships using shared rules across conditions. Disease-specific treatment templates are not a prerequisite.
- Creates a reviewable pathway update.
- Maintains status, history and versions.

### Patient

- Views the approved pathway.
- Sees current status, recorded next steps or waiting responsibilities, and fixed explanations.
- Opens linked guidance and rehabilitation information.

The patient is the main audience for pathway understanding, while the clinician and the clinical system provide and validate the information used to generate it.

## 5. Proposed End-To-End Workflow

```mermaid
flowchart LR
    A[Clinical notes / reports / diagnosis update] --> B[Input adapter]
    B --> C[Normalization workflow]
    C --> D[Structured clinical facts]
    D --> E[Validation and provenance checks]
    E --> F[Pathway update engine]
    K[Curated knowledge base] --> F
    F --> G[Proposed pathway update]
    G --> H{Clinician review}
    H -->|Edit or reject| I[Correction / review record]
    H -->|Approve| J[Versioned approved pathway]
    J --> L[Clinician view]
    J --> M[Patient-facing explanation]
```

The important boundary is that the language model proposes structured information and changes. Deterministic application logic owns pathway state, validation, versioning and approval status.

## 6. Core Domain Model

The project needs a longitudinal patient record while keeping separate concepts separate:

| Concept | Meaning in the prototype |
| --- | --- |
| `Patient` | One person with a stable identifier and a long-term record index. |
| `Condition` | A health condition or diagnosis concept. |
| `ConditionEpisode` | One occurrence, course or recurrence of a condition. A later recurrence should not overwrite an earlier episode. |
| `Encounter` | A concrete clinical contact such as outpatient care, emergency care, admission, follow-up or ICU care. |
| `ClinicalRecord` | A source item such as a clinical note, lab report, imaging report, discharge summary or uploaded document. |
| `ClinicalAssertion` | An extracted or proposed fact linked to evidence; it remains provisional until approved. |
| `Observation` | A measured or observed fact, including a value, unit, time and source. |
| `Medication` / `MedicationRequest` | Medication information or a prescription-related record, with source and status. |
| `CarePlan` | A planned course of treatment, follow-up or rehabilitation. |
| `PathwayTemplate` | Optional future display configuration; it must not add treatment steps that are absent from the records. |
| `PatientPathwayInstance` | A patient- or episode-specific visual projection of approved, source-recorded activities and relationships. |
| `PathwayNode` | One instance step with status, time, evidence, explanation and linked knowledge. |
| `PathwayUpdate` | A proposed or approved change to a pathway. |
| `ReviewRecord` | Who reviewed a proposal, what was changed, and when it was approved or rejected. |

The intended relationship is:

```text
Patient
  ├── ConditionEpisode(s)
  │     ├── Encounter(s)
  │     ├── ClinicalRecord(s)
  │     ├── Observation(s)
  │     ├── Medication / CarePlan
  │     └── PatientPathwayInstance
  └── historical episodes and encounters

Approved source-recorded activities + states and relationships → PatientPathwayInstance
```

One encounter may concern more than one condition. One condition episode may span several encounters. This relationship should not be modeled as a simple one-to-one chain.

## 7. Data Handling Principles

1. Preserve the original input so every structured fact can be traced back to its source.
2. Keep source records, candidate assertions and approved clinical data in separate layers.
3. Give extracted facts a source, timestamp, confidence, verification state and review decision.
4. Mark missing, ambiguous or conflicting information for review instead of inventing a value.
5. Do not silently overwrite an earlier clinical fact or pathway version.
6. Keep patient-specific clinical data separate from general medical knowledge.
7. Treat the approved pathway as a versioned, reviewable projection.
8. Use wholly fictional, high-fidelity synthetic patient data. Include enough relevant patient background to make each case realistic and internally consistent. Do not copy, adapt or de-identify real patient records and describe them as synthetic.

## 8. Agent And Workflow Boundary

The initial prototype should use a controlled workflow with language-model steps, rather than an unconstrained autonomous agent.

The Agent may:

- Extract diagnoses, symptoms, observations, treatments, medications and planned actions.
- Normalize different input formats into the project schema.
- Identify uncertainty, missing information and conflicts.
- Retrieve relevant entries from the curated knowledge base.
- Propose pathway nodes or changes with evidence references.

The Agent should not:

- Invent clinical facts that are absent from the source.
- Freely create medical or drug knowledge.
- Directly overwrite the approved pathway.
- Make an unreviewed treatment decision.

The pathway engine and application code should own node status, transitions, affected-node detection, version creation and approval behavior.

## 9. Knowledge Base Boundary

The knowledge base is separate from patient records and should contain curated, versioned information such as:

- Condition descriptions.
- Treatment and care guidance.
- Medication information.
- Rehabilitation information.
- Patient education content.
- Source, authority and version metadata.

The system may retrieve and cite this content for a pathway step. It should not allow the Agent to silently edit the knowledge base during ordinary pathway generation.

## 10. Prototype Scope

The current scope is a validation prototype, not a production healthcare product.

### Included

- Two synthetic patient cases run through the shared technical workflow: (1) long-term type 1 diabetes care with a clinician-recorded diabetic-foot debridement episode, including its assessment, surgery, recovery and follow-up; and (2) an adult influenza episode with testing, recorded care decisions and outcome.
- Both active cases target complete end-to-end coverage under the same source-to-pathway evidence, realism and review standard; neither is reduced to a compact example. They remain drafts while mandatory acceptance gates are unresolved. Earlier pneumonia, colorectal cancer, cardiac surgery and type 2 diabetes fixtures are retained as archived drafts and are excluded from the active case set.
- High-fidelity fictional source records with sequential updates, realistic patient backgrounds, clinical terminology and workflow for the stated Finnish setting, not only final-state patient snapshots. Keep synthetic provenance in internal metadata and use no real patient identifiers or contact details. The project team uses the prototype internally; do not show synthetic-data or clinical-use warning banners in product screens. No account or permission system is required.
- Keep all human-readable case data and patient-facing prototype text in English, including nested medication instructions and source descriptions. Preserve standardized language codes, Finnish proper names, product names, codes and URLs only where they identify the patient's actual language or the original source; use English display text and explanations so the project team can read the fixture.
- Manual input that simulates a clinician or an EHR update.
- Unstructured notes and reports as input.
- Structured extraction and normalization.
- Pathway generation and incremental updates.
- Clinician review, edit, approve and reject actions.
- Linked knowledge and source information.
- Pathway and review history.

### Deferred

- Direct integration with real hospital EHR systems.
- Production-grade patient identity, access control and clinical deployment.
- Full Finnish healthcare compliance and certification work.
- A complete patient portal or a full replacement for an EHR.
- Support for every disease and every hospital workflow.

## 11. Future Interoperability Direction

The prototype should place an adapter boundary before the internal clinical model:

```text
Manual prototype input
FHIR API
HL7 v2 / v3 / CDA
Vendor-specific hospital APIs
             ↓
Clinical Data Adapter
             ↓
Project Unified Clinical Data Model
             ↓
Normalization → Pathway Engine → Review → Visualization
```

FHIR is a useful future exchange model, but the design should not assume that every Finnish hospital, EHR or interface currently exposes the same FHIR resources. The adapter boundary allows later integration work to vary by source system while keeping the pathway logic stable.

## 12. Suggested Prototype Interface

The central experience should combine three areas:

- Patient and episode navigation.
- The approved visual pathway with node status and history.
- Clinical input, proposed changes, source evidence and review controls.

A patient-facing view can expose the approved pathway and explanations. The clinician view must expose the source data, conflicts, proposed changes and approval actions needed to maintain trust.

## 13. Research Questions And Evaluation

The prototype should help answer three questions:

1. Can varied clinical notes and reports be normalized into a reliable structured representation?
2. Can the system update only the affected pathway steps when diagnosis or care progress changes?
3. Can clinicians review and correct the proposed update with little additional work?

Useful evaluation evidence includes extraction accuracy, correct pathway-node updates, conflict detection, review time, number of manual corrections and whether the pathway explanation remains linked to authoritative sources.

## 14. Decisions Still Open

- Is the first demonstrator primarily a clinician tool, a patient view, or a paired view?
- Which fields are required in the internal clinical schema?
- Which pathway updates can be accepted automatically, and which always require review?
- How should multiple simultaneous conditions be shown together?
- Which curated information sources will be included in the initial knowledge base?
- Which UI and backend libraries best support the workflow after the data model is settled?

## 15. Recommended Immediate Deliverables

1. Define the internal clinical data schema and the two active synthetic patient cases.
2. Define shared medical activity and status models for both cases, with every pathway-relevant fact traceable from source records through reviewed projections to patient-facing items. Each condition uses the same modules; clinical steps come from the records.
3. Specify the input-to-review workflow and the required provenance fields.
4. Build a small prototype for normalization, proposed update and clinician approval.
5. Add the visual pathway and linked knowledge entries after the update loop is working.
