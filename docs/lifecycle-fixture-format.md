# Source Lifecycle Fixture Packages 1.0

The two packages extend the active influenza and type 1 diabetes cases with source identity, booking and order lifecycles, source revisions and isolated delivery scenarios. They are development inputs and evaluation data. They do not implement medical extraction or patient-pathway generation.

## Files and boundaries

| File | Purpose |
| --- | --- |
| `data/synthetic/lifecycle/provider-directory.json` | Fictional provider, system and unit IDs; source availability for the baseline only. |
| `influenza.inputs.json`, `type1-diabetes.inputs.json` | Source references, additional structured source messages, patient mappings and delivery sequences. |
| Matching `.expectations.json` | Expected current source revisions, retained history, detected issues, patient-view changes and facts to preserve. Never extractor input. |
| Matching `.coverage.json` | Exact structured fields and individual text spans accounting for supplemental source facts; original documents link to the original detailed case ledgers. Never extractor input. |
| `authoring/booking-source-map.json` | AI-reviewed source quotations and arrangement inventory used to author the packages. Never extractor input. |

The original two case files remain the clinical-story baseline. The builder repairs their complete-timeline declarations, including the two MRI deliveries; it does not rewrite their clinical text. New pharmacy, nursing closure, report and diagnosis variants are explicitly authored fictional sources. They are not recovered records, actual hospital version history or verified local hospital identifiers.

The current lifecycle input is a project-specific hospital-message format. An exact appointment start with an unknown end is preserved as such. It must not be made into a purported conformant FHIR R4 Appointment by inventing an end time. The original event-scoped FHIR bundles remain separate; these lifecycle variants have not been exported or certified as Finnish hospital FHIR messages.

## Source identity and revision semantics

A record is identified by `(systemId, sourcePatientId, recordId)`. A revision adds `revisionId`; its predecessor is explicit. Revision labels are opaque. Equal local numbers at different systems do not identify one record. The case-scoped patient bindings explicitly map each source identity to the fictional patient. An unlinked source is rejected for that patient rather than matched by demographic resemblance.

Each source revision has an organization, unit, responsible author role, original clinical context time and authored time. Revisions also retain `revisionEffectiveAt` and describe the meaning of `clinicalTime`; a report correction does not move the original examination to the correction date. Planned start, actual performance, completion-evidence time and device-care completion are distinct fields.

`sourceRef` resolves exactly one original source document with matching content hash. The resolver reads the original `sourceRecords` collection only. It never supplies the fixture's final condition snapshot, patient background summary, authored assertions, expected views, review answers or case-specific pathway template to the extractor.

Inline `sourcePayload` messages contain original fictional structured source information plus readable content. Their hashes use UTF-8 canonical JSON: sorted keys, no extra separators, non-finite values rejected and Unicode retained. Internal authoring notes, coverage, expected outputs and the fact ledger are excluded from the source-input builder.

## Scenarios and clinical meaning

Every scenario starts from an explicit prefix of the baseline deliveries and sets `excludeRemainingBaseline: true`. Only its own additional deliveries follow. This prevents a rescheduled appointment from silently inheriting a completed encounter at the old appointment time.

Both cases cover first-contact arrivals, full and latest-only historical import, import followed by a new record and correction, booking correction/rescheduling/cancellation, duplicate and late deliveries, successor-before-predecessor, payload collision, unlinked patient, equal local IDs in different systems, amended/materially corrected/retracted reports, wrong-patient withdrawal, forwarded reports, cross-provider disagreement, missing references and later resolution, and a stale generation-job schedule.

The influenza case also contains an explicit physician reassessment after a corrected laboratory result. The report correction alone does not amend the diagnosis; only the subsequent physician record withdraws the prior confirmation. Expected knowledge attribution changes with that recorded reassessment, while the original dated judgment remains in history. No new medical knowledge or treatment is generated.

The diabetes case additionally covers an actual erroneous prescription transcription followed by correction, prescription closure, dispensing after prescription, the existing IV-to-oral order transition, implemented nursing-frequency changes, temporary nursing-service closure, MRI performance before report availability, and later attachment of the diagnostic report.

- Prescriptions, supplies, patient-reported use and witnessed administrations remain different evidence types. The new pharmacy source explicitly supplies 32 tablets against the existing prescription; it does not establish ingestion or retail pack presentation.
- The IV-to-oral scenario uses the existing cefuroxime stop/administration chart and separate flucloxacillin prescription. It does not invent a medication regimen or rewrite past administrations.
- Nursing plans link continuation and replacement. The later summary supplies implementation evidence and dates, and a separately authored closure record ends the temporary dressing service. Continuing diabetes and preventive foot care remain active.
- MRI request, booking, devices, performance and report are explicitly linked. The scan ran 11:05–11:35; device care completed at 13:45. The later nursing record's time is not the scan time.
- New revisions do not erase performed surgery or other independently supported care. A withdrawn report invalidates that source's current claim, not every historical action a clinician documented.

Each expected patient-view check specifies its target, source keys, expected change and facts to preserve. These are authored acceptance requirements, not generated views or proof of working pathway updates.

## Coverage review

Every original source document retains its original fact ledger. Supplemental structured fields have exact field/value evidence, and readable source content is accounted for by smaller text spans with offsets and exact quotations. Missing/null fields stay unknown. Internal authoring identifiers are audit metadata; old origin quotations are historical context, not current appointment or clinical values.

The automated checker verifies field/span matching and detects omitted coverage. Independent AI source reading checks the clinical and workflow meaning. Field matching alone cannot prove that all meaningful facts were recognized or establish clinical validation.

## What the audit actually runs

`validate_lifecycle_fixtures.py` resolves raw sources, validates identities/providers/times/hashes/coverage and replays source-revision storage. It independently compares the resulting current revisions, retained history and issue codes with the separate expectations.

It verifies that duplicates do not create new source records, late predecessors do not replace successors, incompatible payloads under one revision are rejected, unlinked patients are not merged, and forwarded reports retain one source origin. Partial history and unresolved cross-provider statements are reported explicitly. Full-batch and incremental delivery are compared for the same final source state.

The source-state audit is implemented. Medical fact extraction, actual generated patient views, knowledge rerouting and generation-job publication are **not implemented** here. Those report fields remain `not_run`; a declared processing schedule is not a concurrency test of a running generator. Future generator tests must compare actual patient output with the authored checks and must not pass those answers into the model.

## Rebuild and check

```powershell
python scripts/build_lifecycle_fixtures.py
python scripts/validate_lifecycle_fixtures.py
python scripts/replay_fixtures.py
python -m unittest discover -s tests -v
```

Rebuilding is deterministic and rewrites the authored lifecycle artifacts and baseline replay declarations. After editing the original cases, also regenerate their FHIR bundles and validation reports. All saved reports must refer to the final file hashes.

## Completion and verification, 2026-11-09

| Package | Source-version entries, including intentional duplicate/conflict variants | Isolated scenarios | Fact-ledger evidence entries |
| --- | --- | --- | --- |
| Influenza | 30 | 23 | 361 |
| Type 1 diabetes | 95 | 30 | 1,128 |

Counts describe the artifacts, not their clinical quality. Two independent AI source/workflow reviews found and resolved missing completion links, nursing transitions, misleading correction examples, time-field ambiguity and insufficiently detailed evidence accounting. The final source-revision audit passes all 53 scenarios. The ledgers contain 338 exact text spans and 1,151 structured-field evidence entries in addition to the original case ledgers.

The full repository suite passed 150 tests. The final scheduling-time refinement was followed by all 58 lifecycle tests and all 53 scenario audits passing again. Original case structure/provenance checks, 41 authored patient-view boundary checks, fixed knowledge-catalog routing and complete source-only replay checks passed. All 41 original event-scoped FHIR bundles were regenerated; 659 resource instances passed the separate R4 base-resource model check, with five invalid controls rejected. Lifecycle messages are custom source inputs and are not included in that FHIR result.

The [saved lifecycle report](../data/validation/lifecycle-2026-11-09.json) binds the result to the final packages, ledgers, checker and builder. Existing patient-view, replay and FHIR reports were refreshed and their file hashes checked; earlier reports are retained under `data/archive/validation/before-lifecycle-revision-2026-11-09/`. Rebuilding the authored JSON artifacts produced identical hashes.

This completes the supplemental data-preparation scope. Actual model extraction, patient-pathway generation, knowledge attribution updates and stale-job publication remain the next implementation and evaluation work.
