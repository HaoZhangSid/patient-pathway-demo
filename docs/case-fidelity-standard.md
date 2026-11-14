# Case Fidelity and Completeness Standard 1.0

This is the acceptance standard for every active synthetic patient case. The current active set has two cases: type 1 diabetes with diabetic-foot debridement, and influenza. Both meet the same standard. This overrides any earlier description of a case as "compact" or sufficiently complete merely because it passes structural tests.

## What "100%" Means Here

The project target is 100% coverage of every clinically and operationally relevant fact inside each case's declared care story, with every displayed pathway statement traceable to its source. The two active cases must meet the same depth and evidence requirements. Their natural lengths and numbers of records may differ because their care courses differ.

This does not mean that a fictional record can be proven identical to real patient records from every Finnish hospital. No named hospital system, local record template, or real case corpus has been selected, and no real patient record may be copied or adapted. Therefore the honest target is a coherent, source-grounded, Finnish-care-context simulation at the level of each complete case, not a claim of literal or universal identity. Never weaken the target by calling a short outline "100% realistic".

## Mandatory Gates

Every case must pass every gate below before it may be described as complete or accepted.

1. **Complete case scope.** Define the setting, patient background relevant to care, start and end of the episode, all meaningful encounters and transitions, responsible care roles, and the case outcome. Cover the full declared course: resolution, death, emergency surgery and recovery, or ongoing long-term management, as applicable.
2. **Realistic source records.** Include the source-document types that the declared course would need to explain: for example referral or triage, clinician assessment, diagnostic orders and results, imaging or pathology reports, treatment decisions, medication orders and administrations where relevant, procedure and recovery records, discharge, appointments and preparation, follow-up, patient communication, and outcome documentation. Each document must contain the context appropriate to that document type and point in time. A brief result or appointment notice may naturally be short; a major assessment or discharge summary may not be reduced to a placeholder. Do not pad records with irrelevant facts.
3. **Exhaustive fact accounting.** For every source document, account for every fact that can affect the patient's diagnosis history, what happened, clinician-recorded decisions, tests and results, treatment already prescribed or delivered, appointments and preparation, next steps, patient explanation, or pathway status. Each such fact must map to one or more candidate assertions and, when accepted in the demo workflow, to the corresponding structured clinical projection and pathway evidence. If it is intentionally not structured or shown, record the reason (for example duplicate, irrelevant to the patient view, unresolved conflict, or not supported strongly enough). No material fact may disappear between layers.
4. **Verifiable evidence chain.** Every extracted assertion and pathway node must link to the exact supporting source record and a matching text span or structured field. Preserve author/role, event, authored time, clinical time, received time, status, certainty, and correction/conflict history when applicable. The provenance must let a reviewer follow source -> extracted fact -> reviewed record -> pathway item without guessing.
5. **Clinically coherent timeline.** The patient's background, symptoms, findings, diagnostic refinement, decisions, orders, administrations, appointments, reports, transfers, and outcome must agree across the entire file. Distinguish planned, completed, cancelled, unknown, and entered-in-error information. Do not use a test value alone to invent a diagnosis, admission decision, prescription, or treatment rationale.
6. **Complete patient-facing pathway.** Show what has happened, what the clinician recorded, which tests and treatments were recorded, the current stage, and what is next when the source records support it. Include relevant preparation instructions and report availability. Explain confirmed conditions using the project's maintained, versioned knowledge sources; AI must not invent or vary medical knowledge. Do not present unsupported or unresolved claims as facts.
7. **Credible Finnish context and English content.** Use realistic Finnish public-care roles, transitions, terminology, time zone, units, and workflow for the stated setting. Write all readable case and product-facing content in English. Preserve official source names, standardized language codes, and identifiers needed for traceability. Use fictional identities and never copy or adapt real patient records.
8. **Evidence-based clinical and terminology review.** Check clinical statements, codes, units, medicines, doses, and workflow claims against current authoritative sources appropriate to the jurisdiction. Resolve material questions or change the case so it no longer depends on an unsupported claim. An unresolved item that could change a patient's displayed information or the pathway is a blocker, not a harmless warning. Final acceptance as clinically representative also requires qualified clinical review of case-specific plausibility. Automated or AI review must never be described as review by a clinician.
9. **Equal review depth.** Review both active cases against the same gates, with an independent second-pass review for omissions, contradictions, and unsupported claims. Do not give one case a reduced source bundle or assertion inventory because another case is more detailed.

## Required Coverage Ledger

Each case must have an internal, reviewable coverage ledger. For every source document it records:

| Item | Required content |
| --- | --- |
| Source | Source record ID, document type, author role, relevant encounter, and times |
| Relevant facts | Atomic facts from the document that matter to the declared pathway |
| Extraction | Candidate assertion ID(s) and exact evidence quote/field for each fact |
| Disposition | Reviewed projection ID and pathway node/evidence link, or a specific reason it is not projected |
| Review | Check result, unresolved issue if any, and reviewer type; never imply a clinician reviewer |

The ledger must make omissions visible. A source document with zero extracted facts needs an explicit explanation. Every event that changes or confirms the course needs enough assertions to account for all relevant content; "one assertion per event" is not an acceptable shortcut. The ledger may be stored in each fixture or in a linked internal audit file, but it must be versioned with the case and included in acceptance review.

## Acceptance And Reporting

- Structural validators and unit tests are necessary checks only. They do not establish realism, completeness, clinical plausibility, or equal quality across cases.
- A fixture is **not accepted** while any mandatory gate fails or any material issue remains unresolved. Do not hide this state behind a passing test result or a `WARN` line.
- Do not use JSON line count, byte count, or equal object counts as a realism target. Use the coverage ledger and the mandatory gates.
- Report what was checked, which authoritative sources were used, what remains unresolved, and whether review was automated, AI-assisted, or performed by a qualified clinician. Without qualified clinical review, describe the work as an AI-reviewed draft, not a clinically validated or fully accepted case.
- Literal "indistinguishable from a real patient record" is not a claim we can verify under the current project constraints. If that level of assurance is required, a named hospital workflow and qualified clinical comparison are prerequisites; do not pretend they happened.
