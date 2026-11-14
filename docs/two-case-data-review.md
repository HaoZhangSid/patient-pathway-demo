# Two-Case Data Review

Review date: 2026-11-09. Review type: automated checks and independent AI source-to-pathway review. No qualified clinician or named hospital-system comparison was involved.

## Scope

Only two cases are active. They share the acceptance gates in [the case standard](case-fidelity-standard.md). Different record counts reflect different care courses and do not establish different quality levels.

| Case | Declared care story | What it exercises |
| --- | --- | --- |
| Adult influenza | Telephone triage, assessment, suspected diagnosis, test order, sampling, final report, clinician confirmation and plan, patient message, recovery follow-up | Short acute course; suspected versus confirmed diagnosis; separate test states; a recorded decision not to prescribe; communication sent versus read; documented resolution |
| Adult type 1 diabetes with diabetic-foot infection | Continuing specialist diabetes care, urgent foot-wound assessment, hospital investigation and admission, debridement, postoperative reports, medication changes, discharge, wound reviews and healing, later diabetes review | Long-term care plus a separate acute complication; surgery and recovery; orders versus administrations; investigations that refine uncertainty about bone infection; wound healing while diabetes remains active |

Both datasets are at authoring revision `0.2.0-draft`, using fixture format 0.3. Influenza has seven source documents and received updates, 56 candidate assertions, 63 ledger facts, 38 clinical projections and eight pathway nodes. Diabetes has 34 source documents and received updates, 183 assertions, 221 ledger facts, 170 clinical projections and 27 nodes. Counts describe the artifacts; they are not acceptance scores.

The additional appointments, nursing arrangements, standby prescriptions and chart measurements are newly authored fictional source content. They are not recovered real records. Internal revision metadata distinguishes these authoring changes from observed clinical evidence. Original patient-record comparison and qualified clinical validation have not occurred.

The diabetes source bundle includes a reconciled NovoRapid pump plan, perioperative orders and measured glucose/handover records, ward diabetes monitoring, a cefuroxime order and nine signed administrations, the stop decision, a complete oral flucloxacillin prescription, and discharge/community wound-care and follow-up records. The model preserves these as orders, administrations, reports and communications rather than interchangeable medication summaries.

The foot operation is supported by wound and infection assessment, circulation assessment, imaging of a drainable collection and a specialist decision. It is not inferred from a diabetes diagnosis or a single laboratory value.

## What the checks establish

Coverage ledgers account for the declared source facts and connect exact source quotations to extracted assertions, structured records and pathway nodes, or explain a deliberate omission. Structural checks inspect hashes, quotation matches, IDs, references and time ordering. Format 0.3 also checks that each fact's assertion and projection link to its actual source, that the projection names a corresponding assertion, and that every clinical projection is accounted for. These checks cannot independently prove that every clinically important fact has been recognized; the independent source-reading pass remains necessary.

Every received update now has an authored patient-view expectation with current stage, next actions, nodes, statuses and exact sources. The [patient-view report](../data/validation/patient-views-2026-11-09.json) records delivery/time/resource checks for all 41 views and binds the results to fixture and checker hashes. These snapshots are evaluation answers authored for the cases, not output from an implemented generator. The checker cannot prove that English wording faithfully summarizes a source; independent AI reading of the evolving text was performed separately.

The exporter produces event-scoped FHIR R4 collection bundles. Expected pathway nodes and review answers are excluded. Temporal tests check that future diagnoses, results, completed plans and encounter endings do not appear in an earlier update. A collection bundle is not a transaction request and has not been demonstrated to import successfully into a local HAPI server.

The replay harness audits the inputs and their order. It reports pathway generation and output comparison as not run because no generator is implemented yet. Passing replay checks must not be described as an end-to-end generator result.

[The saved base-resource-model report](../data/validation/fhir-r4-model-check-2026-11-09.json) records parsing against FHIR R4 4.0.1 using `fhir.resources` 6.1.0 and Pydantic 1.10.27 in an isolated temporary environment. All 41 event bundles, containing 659 resource instances (114 influenza and 545 diabetes), passed this model check; five deliberately invalid examples were rejected. The report binds the result to the fixture and exporter file hashes. This checks fields, types, required values and model cardinalities, not Finnish profiles, terminology-server bindings, all FHIR invariants or clinical validity.

The final repository test run passed 84 tests, including 40 exporter tests. Both case/ledger structural checks, all patient-view boundary checks, both replay-input checks and the shared catalog-routing check passed; all 41 event exports were regenerated from the final fixtures. Negative tests include sources withheld despite old timestamps, future report references, premature completion, wrong-source ledger links and missing assertion links. The new case checks distinguish standby prescriptions from administered medicine and MRI preparation from completion and diagnostic reporting. The replay report is saved at `data/validation/replay-2026-11-09.json`. Reports for the earlier 39-event revision are retained under `data/archive/validation/before-completeness-revision-2026-11-09/`.

## Findings corrected in the additional acceptance pass

- Planned appointments, operation/MRI arrangements, preparation, post-discharge reviews and interim communication now appear before their completion records. Diabetes ingestion follows each of its 34 source arrivals instead of ten large retrospective batches.
- Early foot-infection wording no longer names an abscess before supporting imaging and surgical assessment arrive. Multi-document fields now carry explicit source bindings or sourced histories.
- A source with an early timestamp remains unavailable until actually delivered. FHIR references must resolve to currently or previously delivered resources. Provenance includes the sources used for the selected snapshot and uses event-specific IDs, preserving earlier evidence.
- The inpatient encounter stays in progress, without an end date, at the morning culture-report event. It closes only when the discharge source arrives that afternoon. Date-only transfers and month-only arrangements retain their supplied precision.
- Historical text no longer retains misleading current instructions such as "tomorrow", obsolete work-leave dates, or waiting for a review already received. Prescription teaching is attributed to the nurse who performed it.
- The postoperative meal record now explicitly records 48 g carbohydrate, the existing 1:12 ratio, a 4-unit meal dose, no additional correction and a requested 14:00 measurement; the ward chart records its result. This is a revised fictional clinician-recorded plan, not a guideline-generated prescription or clinical validation.
- The foot assessment now explicitly records redness extending 3 cm beyond the ulcer and a subcutaneous collection superficial to fascia, giving the documented moderate-infection classification a clearer basis. The influenza patient is now 41 at the episode, with the same care-story depth, rather than retaining the prior unresolved age-related antiviral rationale. THL's separate antiviral recommendation groups are no longer misread as one combined group.

## Completion of the identified source-record gaps

Source 024 now contains complete fictional standby orders for Lantus SoloStar and NovoRapid, available pen equipment, monitoring and urgent contacts, initial-bridge conditions, low-glucose instructions and return-to-pump arrangements. Structured prescriptions mark these as conditional standby orders. They are never represented as injections actually administered during this episode. The individual basal dose is an explicitly authored clinician order; the Finnish source's illustrative conversion principle does not clinically validate that dose for a person.

Source 027 now gives a prospective two-hour monitoring order and conditional 19:30 stability review. Source 030 records the fictional 19:30 review and a 02:30 fasting-night measurement, between the existing 22:00 and 06:30 measurements. The early order does not claim the later review already happened. The stable fasting-night intervals are 4.5 and 4 hours. These values were designed as new fictional chart content, not inferred from a guideline or recovered from a real patient.

New sources 033 and 034 separate the MRI booking/device order from actual device handling and handover. They record a supervised 40-minute pump suspension, exclusion of the pump and all Dexcom G6 components from the MRI room, capillary glucose checks, prompt reconnection at the established basal rate, a replacement sensor and its two-hour warmup. The patient node covers the complete device-care interval through 13:45, and its sensor completion is supported by the sensor handover assertion. The ward summary no longer falsely claims uninterrupted pump delivery through MRI.

Both cases now contain executable appointment and contact instructions: arrival times, unit reception, preparation, transport or recall arrangements and a callback route. The care facilities are fictional; no real hospital's street address or telephone number is impersonated. Callback `.invalid` endpoints describe prototype input data and do not establish a working hospital communication integration. The Sunday 5 October contact is explicitly an open urgent primary-care service. Nursing orders precede changes from daily dressings to three times per week and then weekly review, and clinic dressings replace the same day's home visit. Work reassessment and the extended certificate connect the sick-leave periods.

Uncertain historical onset and unspecified exact transfer minutes retain their documented precision. Completeness does not require inventing a patient's forgotten date or pretending a fictional service has been verified against a real hospital.

## Source checks

The following official Finnish sources were accessed on 2026-11-09. They support the general care context; they do not validate a fictional patient's individual treatment.

| Source | Checked use |
| --- | --- |
| [THL: Influenza](https://thl.fi/ohjeita-ammattilaisille/influenssarokote/influenssa) | Laboratory confirmation and nasopharyngeal samples; physician assessment of antiviral need; greatest benefit with early initiation; risk of complications |
| [Terveyskirjasto: Influenza](https://www.terveyskirjasto.fi/dlk00570) | Symptoms, testing when appropriate, general recovery, antibiotics versus influenza viruses, and seeking care for deterioration or returning symptoms |
| [Käypä hoito: Insulin-deficiency diabetes](https://www.kaypahoito.fi/hoi50116) | Ongoing insulin need, pump and glucose-monitoring context, acute illness and hospital management |
| [Käypä hoito: Diabetes-related foot problems](https://www.kaypahoito.fi/hoi50079) | Foot assessment, circulation, infection, microbiological sampling, off-loading, antimicrobial context and surgical debridement |
| [Terveyskylä: Surgery and insulin-treated diabetes](https://www.terveyskyla.fi/diabetestalo/diabeteksen-omahoito/diabeteksen-hoito-vaihtelevissa-tilanteissa/diabetes-ja-leikkaus/leikkaus-ja-insuliinihoitoinen-diabetes) | Individual agreement about continuing a pump, responsibility for treatment and measured blood glucose during surgery |
| [Terveyskylä: Insulin-pump backup system](https://www.terveyskyla.fi/diabetestalo/diabeteksen-omahoito/pumppuhoito-diabeteksessa/insuliinipumppuhoidon-varajarjestelma) | A backup plan needs individual injection instructions and equipment; a contact route alone does not establish a complete replacement prescription |
| [NovoRapid product information](https://pharmacafennica.fi/spc/2989160) | Insulin identity, pump use and availability of another delivery method if the pump fails |
| [EMA: Lantus product information](https://www.ema.europa.eu/en/documents/product-information/lantus-epar-product-information_en.pdf) | Insulin glargine 100 units/mL, the 3 mL SoloStar pen and individually adjusted once-daily dosing; not validation of this case's standby dose |
| [JBDS-IP: Insulin pumps in hospital](https://pmc.ncbi.nlm.nih.gov/articles/PMC10210119/) | MRI pump exclusion, supervised removal up to one hour, reconnection and residual long-acting insulin at restart; supporting UK professional guidance, not Finnish national policy |
| [Dexcom: G6 and MRI](https://www.dexcom.com/faqs/use-dexcom-g6-during-mri-ct-scan-or-diathermy?ipc=FI) | Stop the session and exclude G6 sensor, transmitter, receiver and smart device from MRI |
| [Fimea: Cefuroxime product information](https://spc.fimea.fi/indox/nam/html/nam/humspc/8/25519738.pdf) and [Flucloxacillin Orion product information](https://pharmacafennica.fi/spc/2936331) | Recorded medicine identity and adult dosing ranges; these do not establish the suitability of a fictional patient's individual treatment |

The influenza sources support an individual physician decision, not a rule that illness day or outpatient status alone excludes antiviral treatment. The current case records improving illness in a 41-year-old adult without reported relevant chronic disease. The sources do not establish a named local provider's threshold for ordering this outpatient PCR panel. Individual suitability and local workflow remain separate case-review questions.

The review uses the source revisions available on the review date. Some revisions postdate the fictional care events. This is a retrospective consistency check, not evidence that those revisions were available to the fictional clinician at the time.

## Knowledge maintenance

[The versioned source catalog](../data/knowledge/catalog-v0.2.json) gives both cases stable knowledge IDs, fixed entry versions, selected original articles, source-language metadata and revision digests. The diabetes links point to the actual patient articles, [khp00125](https://www.kaypahoito.fi/khp00125) and [khp00087](https://www.kaypahoito.fi/khp00087), rather than the professional guideline's summary section.

The selected feature is fixed source linking. An English title identifies a Finnish-language source; it does not translate the article. A separate English full-text publication mode is not required for this selected feature. No medical paragraphs are generated or translated at runtime. A digest records the checked version but does not prevent the publisher from changing its website. New content revisions require a new recorded review and catalog version; a live original-source link cannot be presented as a frozen local article.

## Clinical terminology representation

The selected adapter preserves source clinical names through `CodeableConcept.text` and records source units without unsupported local-range interpretation. [FHIR R4 CodeableConcept](https://hl7.org/fhir/R4/datatypes.html#CodeableConcept) permits text without coding; the checked [Finnish Base Observation](https://hl7.fi/fhir/finnish-base-profiles/2.0.0/StructureDefinition-fi-base-observation.json), [Condition](https://hl7.fi/fhir/finnish-base-profiles/2.0.0/StructureDefinition-fi-base-condition.json) and [Procedure](https://hl7.fi/fhir/finnish-base-profiles/2.0.0/StructureDefinition-fi-base-procedure.json) definitions do not universally mandate a clinical code. The prototype emits no unverified Finnish ICD-10, procedure or local laboratory codes. A later coded hospital adapter needs verified mappings and profile checks. This text-preserving mode does not claim Finnish profile conformance.

## Acceptance state

An additional [update and cross-provider audit](pathway-updates-and-data-readiness.md) distinguished the original clinical-source coverage from missing lifecycle requirements. The [supplemental lifecycle packages](lifecycle-fixture-format.md) now provide actual fictional source revisions/retractions, booking/order lifecycle records, stable provider identities and patient mappings, dispensing, nursing implementation/closure and historical-import scenarios. They preserve the original two care stories and isolate alternative branches. Their source-state audit is implemented; their patient-view expectations are authored evaluation answers, not generated output. The original base case files still do not contain pharmacy dispensing; the explicit new dispensing source resides in the diabetes lifecycle package.

The source-authoring improvements and supplemental lifecycle data have been independently checked with AI assistance. They support the next generator-development stage with separate evaluation answers. Both cases remain AI-reviewed drafts under the case standard: case-specific clinical suitability has not been reviewed by a qualified clinician. The retained clinical-review blockers describe that unperformed verification and do not claim that AI review substitutes for it. Named-hospital equivalence, coded-interface certification and real integration are also not claimed. Optional adapter mappings and a separate English full-text feature are no longer mislabeled as missing requirements for the selected prototype modes.

These are internal development records, not extra product screens, account permissions or patient warning banners.
