# Pathway Updates and Data Readiness

Decision and original read-only case audit: 2026-11-09. This is the implementation contract for incremental arrivals, historical import and corrections. It supplements the [data specification](data-specification.md) and [case standard](case-fidelity-standard.md). The audit tables below record the original baseline gaps; see the completion record at the end and the [new lifecycle packages](lifecycle-fixture-format.md) for the supplemental data and implemented source-state audit. The pathway generator remains unimplemented.

## 1. Two ways to start, one continuing record

- **Start at first contact:** receive the triage record, show the documented contact and booked next action, then add assessments, orders, reports and subsequent care as they arrive. A diagnosis, treatment, discharge or recovery not yet recorded must not appear as a personal future plan.
- **Import existing history:** receive a batch of existing records, assemble their documented history and current arrangements, then accept further records through the same update process.

A batch can contain full source revision history or only the latest available versions. These are different inputs. Latest-only records cannot reconstruct what the system or clinician knew at every past moment. Historical clinical dates must not be treated as proof that a record was available on those dates.

With the same available record revisions and the same rule, extraction and knowledge versions, a batch and an incremental sequence must converge on the same current supported facts and statuses. Their received-time audit histories can differ. Current stage is tracked per care course: foot-wound healing does not end ongoing type 1 diabetes care.

Test update-mechanism equivalence using the same fixed extracted facts, then test extraction from original records separately. A matching model/prompt version alone does not guarantee identical extraction results. Compare facts, statuses and evidence; patient-facing wording need not match character for character. Fixed extraction answers belong only in the explicitly labelled downstream test, never in the raw-document extraction test.

## 2. What a source update must identify

| Information | Required meaning |
| --- | --- |
| Patient and source | Stable internal patient ID, source organization/system and source patient ID; explicit cross-system mapping. Matching a name and birth date alone must not merge patients. |
| Record identity | A source-scoped logical record ID, independent of document content and pathway position. Two hospitals can both have record `123` without referring to the same record. |
| Revision | Immutable revision ID, explicit predecessor/replaced revision when available, and the source's ordering rules. An opaque version string must not be sorted alphabetically to determine freshness. |
| Change meaning | New record, correction, amendment, retraction/entered-in-error, or a new care decision. A real appointment cancellation is not the same as retracting an appointment entered by mistake. |
| Time | Clinical occurrence/effective time, authored/revised time and received time, retaining source precision and timezone. |
| Accountability | Source author or responsible role, organization, status, correction reason when supplied, and original text or structured payload. Missing values remain explicitly unknown. |
| Delivery | Delivery ID and payload digest for detecting repeats or incompatible payloads under one revision ID. Content equality alone does not establish that two clinical records are the same. |
| Relationships | Encounter/care-course membership and explicit links between order, booking, performance, result, prescription, dispensing and administration, where supplied. |

Keep every received revision. A late predecessor cannot replace its identified successor. If a source supplies no usable ordering/replacement evidence, retain the ambiguity; received time alone is not clinical authority. An unexplained record absence in a partial import is not a deletion or cancellation. A forwarded copy of another provider's report must retain its origin rather than become a second independent result.

FHIR R4 can carry resource identity, version metadata, provenance and resource-specific statuses, but the adapter still needs explicit update semantics. A document revision, an updated resource and a deleted resource are not interchangeable. The current `sourceSystemVersion` describes software, not clinical record revision history.

## 3. How a correction changes the pathway

The trace must remain: **source revision → extracted fact → pathway item → summaries, next actions and knowledge selection**. A pathway item's ID must be independent of its visible step number. If an earlier event is inserted, later cards may move without becoming new items.

| Example | Expected update | History that must survive |
| --- | --- | --- |
| Step 3's appointment time was mistyped | Correct the booking card, next-action time and any preparation/reminder explicitly tied to it. Do not derive a new clinical instruction such as fasting duration. | Old recorded value and correction reason; unrelated steps retain their identities and content. |
| Hospital actually moves an appointment | Record the genuine rescheduling, update the live booking and dependent logistics from supplied records. | Previous arrangement and the rescheduling event; completed encounters remain completed. |
| A laboratory amends a report | Replace the current report facts, identify summaries relying on the old version and show that a previously quoted result was corrected. | The old report and the clinician's earlier dated interpretation. A corrected result does not itself amend the clinician's diagnosis or cancel treatment. |
| A clinician explicitly corrects a diagnosis | Update the current diagnosis and any affected current summary or knowledge link. Recorded future plans are changed only when corresponding evidence supports it; unresolved dependencies need clarification. | The earlier judgment at its original date, completed debridement and actual administrations. |
| A prescription is corrected, stopped or replaced | Apply the specified operation to the correct prescription; distinguish a corrected record from a new treatment decision. | Previous prescription versions, separately documented dispensing and actual doses already given. |
| A record was assigned to the wrong patient | Retract its contribution for that patient and flag dependent assertions with no remaining support. A transfer to another patient needs explicit identity evidence. | Internal source/revision history identifying the retraction. The current patient view must not retain another person's clinical details. |

“Only step 3 changes” is not a universal rule: a correction may affect step 8, the current-stage summary or much of the pathway. Check dependencies across the whole patient record. Preserve an item supported by other independent sources; flag unresolved disagreement instead of silently selecting the last arrival.

For the small prototype, ordinary code may recompute the complete view from current supported facts and compare it with the previous view. Reuse extracted results for unchanged source revisions, keep stable item IDs, and display the actual changes. This avoids making a language model rewrite ten cards because one record changed. Cache reuse must also account for extraction/rule versions. Publish an internally consistent new view, with its supporting revision IDs, rather than briefly mixing old summaries with new reports.

Process updates sequentially per patient or verify the input-state revision immediately before publishing. An older generation job that finishes late must not overwrite a view built from newer source revisions; stale results must be discarded or recomputed against the current state.

General medical information continues to come from the maintained catalog. Patient updates select an appropriate entry and recorded version; they do not generate new medical paragraphs. A catalog revision is a separate, traceable reason for updating a link or maintained explanation.

## 4. Actual coverage of the two active cases

This audit examined source records, input events, clinical projections and replay declarations. It did not infer completeness from line counts or passing format checks. Resource counts below refer to `clinicalProjections`, not every generated FHIR bundle resource.

| Area | Existing evidence | Remaining requirement |
| --- | --- | --- |
| Gradual arrival | Influenza: 7 source documents/7 events. Diabetes: 34/34. Sources distinguish clinical, authored and received times. | Demonstrate generation at each arrival; current saved patient views are authored expectations. |
| Background and continuing care | Diabetes review, existing insulin/pump plan, allergy record and nursing follow-up; influenza triage/assessment history. | Bound the known history and identify unavailable external sources; absence of a record is not a universal negative finding. |
| Prescriptions and medication use | Diabetes: 7 MedicationRequest, 11 MedicationAdministration and 3 MedicationStatement projections. Sources include 018, 024–028 and the subsequent medication review. | Exercise correction, stop/replacement and conflicting source scenarios. Keep prescription, administration and patient report distinct. |
| No prescription where appropriate | Influenza source 005 records the clinician's no-antiviral/no-antibiotic decision. | Do not add a prescription merely to equalize resource counts. |
| Pharmacy dispensing | No MedicationDispense record in either case. | Before showing medicine as collected, add explicitly authored dispensing evidence. Until then display dispensing as unavailable, not uncollected. |
| Tests and reports | Influenza PCR report; diabetes observations plus X-ray, ultrasound, MRI and culture reports. | Add amended/retracted report versions, including a later arrival of an earlier revision. |
| Booking and preparation | Appointment times, reception, preparation and callback details exist in source text and Communication records. | Give actual bookings stable identities and explicit lifecycle records. The sole Appointment projection is a proposed annual review without an exact date, not the confirmed bookings. Add correction, cancellation and rescheduling cases. |
| Surgery and admission | Assessment, admission, preoperative/anaesthetic documentation, debridement, postoperative course, discharge and MRI device handover. | Ensure later corrections preserve independently supported completed care. |
| Care across organizations | Health centre, laboratory, hospital, diabetes clinic, wound clinic and community-nursing context appear in the care story. | Add stable organization/unit identities, source namespaces, source patient mappings and explicit handover links. Current institution descriptions and author roles alone do not exercise cross-system integration. |
| Record corrections | No true source-record replacement/retraction chain. `authoringRevision` describes edits to the fictional dataset. | Add immutable original/corrected versions and separate delivery events. Dataset editing is not a runtime correction test. |
| Duplicate, late and conflicting arrivals | Content-hash reporting exists in the harness. | Active-case scenarios must exercise record/revision identity, old-version arrival, forwarded copies and unresolved conflicts. |
| Historical import | Existing records contain retrospective history. | Add bulk import followed by new arrivals and corrections. Compare supported final state with incremental delivery without fabricating missing past revisions. |

Inspection anchors: `doc-flu-001-triage`, `doc-flu-004-pcr-report`, `doc-flu-005-physician-result-note`; diabetes source IDs 008/009/014/015 (reports), 018 (oral prescription), 027/028 (IV order and administrations), 029/032 (discharge and nursing), 033/034 (MRI plan and device completion). The proposed annual appointment is `proj-assert-t1d-022-05`.

## 5. A complete test patient is not a claim of universal data access

The authoring target is every pathway-relevant fact across **all providers involved in the two declared care stories**, including prescriptions, bookings, orders/results, transfers, nursing, communications and follow-up. Track each source's available date range, last successful receipt and whether data is not connected, not yet received, partially supplied or supplied for the declared scope. “No prescription found in this feed” cannot become “the patient takes no medicine.”

Do not require every database field from every Finnish institution before a prototype can function. Do require an explicit account of every relevant fact in the declared journeys and every missing source. Intentionally incomplete delivery scenarios belong alongside a well-accounted-for baseline: the product must remain truthful while waiting for information. New fictional records must be authored and reviewed as source content, not filled in by the pathway generator.

## 6. Development and acceptance sequence

1. Complete the source identity/revision contract and provider directory for both cases. Separate source input from authored evaluation answers. The current replay input includes `candidateAssertions`; these must be excluded from an extraction evaluation. They can only be explicit inputs to a separately labelled downstream assembly test.
2. Add source-grounded booking, dispensing where claimed, correction and cross-provider variants. Keep each alternative scenario separate from the baseline; do not silently change the clinical story while adding software tests. Each variant needs before/after source payloads, arrival order, expected affected items and expected preserved facts.
3. Repair the baseline replay declarations: influenza currently has none; diabetes omits the two MRI arrivals although the 34 actual events and exports exist. A declaration is not a passing generator test.
4. Implement the shared ingest/store/extract/project flow, then compare actual generated views against the expectations below. Only after this can these behaviours be described as working.

Apply common import and correction scenarios to both cases. Exercise a clinical operation only where it belongs in the declared care story; prescription changes use the diabetes case.

| Required scenario | Acceptance result |
| --- | --- |
| First record only, then records one by one | No later diagnosis, report, completed action or patient-specific plan leaks into the early view. |
| Historical import, followed by a new record and correction | Same continuing store and revision rules; latest-only import does not invent earlier knowledge states. |
| Equivalent full batch and incremental arrivals | Same current supported facts, statuses and evidence, with stable semantic item identity. |
| Typo correction versus real appointment rescheduling | Different audit meaning; correct current logistics; unaffected items retained. |
| Report amendment and retraction | Current source claims updated; old report retained internally; clinician interpretation not silently rewritten. |
| Prescription correction versus stop/new order | Correct current order and lineage; actual administrations preserved. For influenza, keep the no-prescription baseline and test the medication adapter using the diabetes case. |
| Duplicate delivery and a delayed predecessor | No extra clinical event and no regression to an obsolete revision. |
| An old generation job finishes after a correction was published | Its stale result cannot overwrite the newer patient view. |
| Two providers disagree; one forwards the other's report | Disagreement remains visible as unresolved; a forwarded copy does not count as independent confirmation. |
| Referenced source temporarily missing | Missing relationship/data recorded explicitly; no invented report or completion. |
| Relevant source withdrawn or assigned to wrong patient | Unsupported current claims removed/flagged without erasing independent valid facts or exposing another patient's data. |
| One correction affects several separated steps | All dependent summaries/actions/links checked, with unaffected stable items retained. |

## 7. Completion of the supplemental data package

The [lifecycle packages](lifecycle-fixture-format.md) now add the provider directory and source patient mappings; explicit booking and fulfilled-order records; original/corrected/retracted source revisions; dispensing and nursing closure; and isolated import, duplicate, late, conflict and missing-source scenarios. The baseline replay declarations now include every actual event, including both MRI arrivals. The raw-input boundary excludes authored candidate assertions and case-specific answer templates.

Separate expectations specify changed and preserved facts, and source fact ledgers retain exact structured and text evidence. A source-state audit checks the actual revision-storage outcomes and batch/incremental equivalence. This supplies the missing development data for the declared lifecycle behaviours; source namespaces, new source messages and revision labels are fictional authored additions.

**Readiness:** the supplemental lifecycle data package is ready for generator implementation and evaluation within these two declared care stories. Actual extraction, patient-view updating, knowledge selection and stale generation-job publication still require implementation and output comparison. No lifecycle-generator tests have run, and the data checks do not establish clinical validation or named-hospital equivalence.
