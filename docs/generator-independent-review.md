# Independent review of actual generator extractions

Review date: 9 November 2026. Reviewer: an independent AI review pass, separate from extraction and projection implementation. This is not review by a qualified clinician.

The 12 requested source documents were compared with their actual cached model extractions. The review found one patient-task classification error and one minor wording problem. Both are now mitigated in the runtime preparation layer, with the original cached answers preserved for audit. No omitted critical insulin dose, glucose threshold, antibiotic schedule, arrival instruction, or escalation instruction was identified in these 12 documents. This limited review does not establish whole-case completeness or clinical validation.

## What was reviewed

The review read original `SourceEnvelope.sourcePayload` content loaded by `load_cases()`, then retrieved the corresponding result from the configured `.runtime/pathway.sqlite3` store with `Store.get_cached(Extractor.cache_key(source))`. No extraction or generation request was made for the review. No authored candidate assertions, reviewed projections, expected outputs, saved pathways, or test answers were used as comparison material. Neither extraction logic nor cached answers were changed.

All 12 cache entries record `mode=model`, `status=completed`, and `model=response_model=gpt-6.1-sol`. The entries contain 94 facts from the seven influenza documents and 102 facts from the five selected diabetes documents. Counts identify the reviewed material; they are not completeness criteria. Fact numbers below are one-based positions in the cached `facts` array.

The comparison covered supported clinical statements, numerical values and units, medication identity and regimen, conditions and prohibitions, appointment and arrival times, source uncertainty and negation, performed versus planned care, and whether `patient_action` described a patient task or a staff duty. Evidence quotations were read with the source text, rather than treated as proof that the resulting interpretation was correct.

## Findings that require attention

### R1 — Anaesthesia responsibility is marked as a patient task

- Source: `doc-t1d-025-perioperative-diabetes-order`, fact 5, cache `82cb9a0b0fed297b5e62c479924fa7e06bfa8ed994d23a3f5bd009470e611fa7`.
- Source statement: “The anaesthetist is responsible during anaesthesia and recovery; the patient does not operate the pump while anaesthetised.”
- Actual result: activity `Perioperative insulin pump responsibility`, `status=ordered`, `patient_action=true`; text: “The anaesthetist is responsible during anaesthesia and recovery. The patient must not operate the pump while anaesthetised.”
- Finding: the clinical responsibility is preserved, but the task flag assigns a staff responsibility during anaesthesia to the patient. The patient cannot act on a task while anaesthetised. This belongs in the recorded responsibility or care plan, rather than the patient's pending actions.
- Impact: a downstream view that trusts the task flag can place a staff duty in “What happens next.” This is a patient-task classification defect, not a lost insulin dose. It needs an explicit, reviewable responsibility rule or extraction correction strategy. It must not be hidden by editing this cached answer.
- Severity: material presentation defect in this review's scope. The original cached classification remains available for audit; the runtime mitigation was independently checked below.

### R2 — The message extraction adds an unnecessary claim about missing detail

- Source: `doc-flu-006-patient-message`, fact 12, cache `a5bf4116b988974b5a1cc0b183dc35b31e4e0df66b4f87ab38a809e95365503a`.
- Source statement: “The sent message includes the booked 10 February 10:00-11:00 nurse-call window and the nurse-callback action if that call is missed.”
- Actual result: “The message includes a nurse-callback action if the booked call is missed; the specific action is not stated in this source.” The fact remains conditional and has no new scheduled time.
- Finding: the appended statement about a missing “specific action” is editorial commentary. The source already identifies the nurse-callback action. It should preserve the conditional callback reference without implying that this named action is absent. The source does not support inventing a phone number, detailed interface operation, or guarantee of contact.
- Impact: minor ambiguity in the patient explanation. The extraction still preserves the missed-call condition; it does not create an immediate appointment.
- Severity: wording issue; no changed medicine, date, or clinical decision identified. The original cached wording remains available for audit; the runtime mitigation was independently checked below.

### Mitigation verification

After the findings were reported, the implementation added generic source-only rules in `prepare_extraction`. This reviewer then called `prepare_extraction(Extraction.model_validate(cached['extraction']), source)` for both affected entries and compared the cache before and after the call.

| Finding | Independently observed prepared result | Disposition |
| --- | --- | --- |
| R1 | The anaesthetist responsibility text is preserved, while `patient_action` becomes `false`. | Resolved for runtime task classification by a rule that recognizes explicit staff responsibility. The raw model flag remains unchanged in the cache. |
| R2 | The unsupported editorial qualifier is removed. The prepared text is the exact supporting source sentence: “The sent message includes the booked 10 February 10:00-11:00 nurse-call window and the nurse-callback action if that call is missed.” Its status remains conditional. | Resolved for runtime display by falling back to source wording when the model adds an unsupported absence qualifier. The raw model wording remains unchanged in the cache. |

For both entries, `Store.get_cached(cache_key)` was identical before and after preparation. The rules do not use case IDs, ledger answers, or manually rewritten cached facts. This check verifies these two mitigations; it does not claim that every possible responsibility or editorial phrasing is recognized.

## Source-by-source comparison

| Source | Actual facts | Facts checked against the original document | Review result |
| --- | ---: | --- | --- |
| `doc-flu-001-triage` | 18 | Symptom onset on 1 February; reported 39.1 C maximum; exposure attributed to the partner; red-flag denials and health/medicine/allergy background; assessment rationale; 4 February 09:20 booking and 09:10 arrival; entrance/reception; items to bring and no fasting; weekday 08:00–15:00 callback, 116117 and 112 conditions. | No material omission or unsupported treatment found. Background and negative findings are not patient tasks. |
| `doc-flu-002-physician-assessment` | 18 | All five vital-sign values and room-air qualifier; examination; influenza-like illness versus unconfirmed influenza A; no focal pneumonia finding; PCR targets and specimen; home disposition; clinician responsibility to review; 09:45 sampling; no fasting; expected 12:00–14:00 call and its non-guaranteed nature; conditional callback if missed. | No material omission found. The expected call window is not presented as a guaranteed result time. The physician's review duty has `patient_action=false`. |
| `doc-flu-003-specimen-collection` | 3 | Nasopharyngeal specimen, actual collection at 09:47 on 4 February, three PCR targets, and sending to microbiology. | Performed collection is distinct from the order; no invented laboratory-arrival time, result, or patient task. |
| `doc-flu-004-pcr-report` | 4 | Final report, influenza A detected, influenza B and SARS-CoV-2 not detected, and specimen type. | Negative tests remain results with negation; the report does not manufacture a prescribing decision or a patient task. |
| `doc-flu-005-physician-result-note` | 25 | Clinician-confirmed influenza A; telephone review and reported improvement; preserved negative symptoms; encounter-specific decisions not to prescribe antiviral or antibiotic; no identified bacterial complication; rest/fluids; symptom relief with no invented product or dose; safety-net conditions; 10 February 10:00–11:00 call, no travel/fasting, missed-call action, and urgent-contact routes. | No material omission or invented medication found. Decisions remain specific to this encounter rather than general influenza advice. |
| `doc-flu-006-patient-message` | 12 | Message sent, all three reported PCR outcomes, physician's no-antiviral/no-antibiotic plan, rest/fluids/symptom relief, worsening/recurrence condition, booked follow-up window and missed-call callback. | No claim that the patient read the message. R2 identifies an unnecessary qualifier in fact 12. |
| `doc-flu-007-follow-up` | 14 | Completed 10 February call; reported fever resolution on 6 February; returning energy and improving residual cough; five red-flag denials; nurse review and physician discussion; physician-recorded episode resolution; no further appointment; conditional contact if symptoms worsen or return. | The final safety-net instruction remains conditional. No immediate follow-up appointment is invented; see the endpoint check below. |
| `doc-t1d-024-insulin-device-plan` | 32 | NovoRapid identity, 100 units/mL and 10 mL vial, subcutaneous manual-pump use, separate Dexcom G6 and no dosing link; all four basal rates and 18.0-unit total; meal ratio 1 unit/12 g, correction 1 unit/3 mmol/L toward 6 mmol/L and four-hour active-insulin rule; reconciliation and supplies; failure escalation; conditional Lantus 22 units every 24 hours, one 3 mL pen and injection recording; explicitly physician-selected 18×1.20=21.6 rounding; no basal overlap; conditional 2-unit bridge with both glucose and prior-dose conditions; monitoring intervals; 4 mmol/L, 15 g and 15-minute low-glucose instructions; 112/no oral intake if unable to swallow; team-confirmed restart after at least 24 hours and zero basal for earlier meal use. | No omitted critical value or restriction found. The physician's documented calculation is copied as recorded context, rather than a new model-calculated dose. Standby injections and restart remain conditional. |
| `doc-t1d-025-perioperative-diabetes-order` | 16 | Reconciliation at 08:15; NovoRapid strength and unchanged 18.0-unit profile; functioning accessible pump; continued basal and omitted fasting meal boluses; hourly capillary checks and 8–10 mmol/L target; supplementary sensor use; glucose/ketone/device/procedure escalation; replacement before stopping basal; midnight food restriction and 07:30 clear-water limit; inserted IV line; ordered 100 mL/hour crystalloid; conditional return to meal boluses and staff handover/checks. | Numerical and safety instructions retained. R1 identifies the staff-responsibility task flag. Most staff orders correctly have `patient_action=false`; clear-water permission is historical rather than a pending task. |
| `doc-t1d-026-anaesthesia-glucose-chart` | 19 | Four timed glucose values 8.6/9.2/8.9/9.5 mmol/L; continuous 0.80-unit/hour pump delivery and negative interruption/correction/hypoglycaemia-treatment statements; actual IV infusion 09:00–11:30 at 100 mL/hour and documented 250 mL; 11:30 recovery, pump check and handover; 12:00 48 g meal and nurse-witnessed 4.0-unit bolus using recorded ratio; pre-lunch 9.4 mmol/L; no additional correction; nurse's 14:00 recheck and unavailable result. | Ordered, witnessed and negative administration records remain distinguishable. The 14:00 ward-nurse recheck has `patient_action=false`. No result or new insulin dose is invented. |
| `doc-t1d-018-antibiotic-order` | 9 | Flucloxacillin Orion 750 mg film-coated tablet, oral one-tablet regimen, 8–18 October dates and overall 14-calendar-day course from 5 October; first-day 15:00/23:00 doses; 9–18 October 07:00/15:00/23:00 schedule; 32-tablet quantity and no repeats; food intervals, 250 mL water and posture; nurse counselling. | No critical schedule, quantity or administration instruction omitted. Prescription quantity is not falsely described as a completed dispensing event. |
| `doc-t1d-029-discharge-care-instructions` | 26 | Daily nurse dressing through review and earlier replacement conditions; saline/layers and no soaking; shoe/crutches, heel loading and walking limits; demonstrated competency and spouse support; sick leave through 19 October and reassessment; unchanged pump/new antibiotic reconciliation and no other new regular medicine; no pain at rest/no take-home analgesia request; 10 October 10:00 review, 09:50 check-in, complete entrance/lift/reception and preparation; all urgent-contact conditions; meter confirmation and diabetes escalation; teach-back; accepted home-nursing referral and 9 October 08:00–10:00 visit; call before arrival, retain hospital dressing, weekday callback and do not wait for urgent help. | No material omission found. Nurse dressing changes and transfer of the care plan are not assigned as patient tasks. The booked home visit is distinct from a completed visit. |

## Endpoint and changed-booking checks

`doc-flu-007-follow-up` fact 14 has `status=conditional`, `patient_action=true`, and no scheduled start or end. Its exact condition is “if symptoms worsen or return.” Keeping that contact advice available is supported by the final document; turning it into an immediate booked follow-up would not be. Fact 13 separately records “No further appointment is arranged,” with `is_negated=true` and `patient_action=false`. Completed follow-up fact 1 also has `patient_action=false`.

As an additional check, the existing actual cache entries for `influenza-booking-corrected`, `influenza-booking-moved`, and `influenza-booking-cancelled` were read. The correction uses the new 10 February 09:30 time; the move uses 11 February 10:00. The cancellation fact has `status=cancelled` and `patient_action=false`; no separate preparation task was extracted from that cancelled revision. Its old `scheduled_start` remains a property of the cancelled booking and must not become a new appointment.

Earlier, still-correct source documents naturally retain their original booking and preparation facts. The extraction layer alone does not prove that the final view suppresses superseded appointments, completed sampling preparation, missed-call contingencies after a completed call, or old instructions after episode resolution. That requires the projection's source-head, relationship, and endpoint logic and a separate review of its output. This review does not claim that reading a correctly cancelled fact establishes that whole lifecycle behavior.

## Cache identity for reproduction

| Source | Actual extraction cache key |
| --- | --- |
| `doc-flu-001-triage` | `d6fc294251da0e002de2d514edbdc7c33114986e27b7dd71905608ebce302b90` |
| `doc-flu-002-physician-assessment` | `0feae92e9120e18b230d84fb0cfaa0776229718717e444e724361c00df5ac908` |
| `doc-flu-003-specimen-collection` | `d0a4788ec3ba62c50e5d7dd2da4de15a5049340f5dc20c21ddd33bb13f203681` |
| `doc-flu-004-pcr-report` | `94fe515b2b28b428bef396cd23dfca219694f3232bb4d86d16e34df9328a4139` |
| `doc-flu-005-physician-result-note` | `93fefbaaf532d9ead02853dafa19eae12f3f3645164a0ae1f53d30ebaa5db8c6` |
| `doc-flu-006-patient-message` | `a5bf4116b988974b5a1cc0b183dc35b31e4e0df66b4f87ab38a809e95365503a` |
| `doc-flu-007-follow-up` | `f35394b31352781af08cf210fffffa158846d1fd23658625c8921f94f757c896` |
| `doc-t1d-024-insulin-device-plan` | `f203415325a66fdd97ac57efde1765a105f1e801f3eb4d509cf3ec991d397a95` |
| `doc-t1d-025-perioperative-diabetes-order` | `82cb9a0b0fed297b5e62c479924fa7e06bfa8ed994d23a3f5bd009470e611fa7` |
| `doc-t1d-026-anaesthesia-glucose-chart` | `7847408ac01b94950dcec8d0821748f7cc1c988d884ee30e0718cab5b46fce58` |
| `doc-t1d-018-antibiotic-order` | `d31d36b1aea84812898b43b03442aa23453cb64ad69721111b5435736f0d4a9b` |
| `doc-t1d-029-discharge-care-instructions` | `29d184e55350ef446428a3190acba6b2660f6a16b5fbec0fc1240a537fa7b2fc` |

## Limits and disposition

This was an AI-assisted source-to-extraction review of the requested material, not a review of all diabetes source documents, every revision scenario, the complete projected pathway, or the medical plausibility of either whole case. No external clinical guideline check, named-hospital record comparison, or qualified clinical review occurred in this pass. Those gates remain governed by the Case Fidelity and Completeness Standard.

R1 and R2 remain visible findings against the recorded model output, with their runtime mitigations verified above. A structural test, exact-quote check, successful replay, or polished screen does not establish case acceptance. Further findings and mitigations should likewise preserve the original cached evidence.
