# Product Goal And Demo Acceptance

This is the product target for the prototype. Read it with `AGENTS.md` before changing the pathway generator or its screens. `patient-consistency-progress.md` is the only place that records current work status.

## Product Goal

Turn fictional healthcare records into a clear, useful patient pathway. Records may arrive one at a time or as an existing history. As each new record is reviewed and confirmed, the pathway explains what happened, what is still waiting, and what the patient needs to do next.

The clinician view supports review of automatically organized information. It should not require clinicians to re-enter facts already present in the records. The patient view explains the same confirmed information in everyday language and can also show fixed knowledge for patients and caregivers.

This is a Finland-only concept prototype. It is not a production patient portal, a real hospital integration, a clinical decision system, or proof of equivalence to a Finnish hospital record.

## Product Rules

- Use shared activity types such as visit, assessment, diagnosis, test, result, procedure, medicine, appointment, care instruction, communication, and follow-up. Do not require a disease-specific pathway template.
- Treat the source record as the authority for an individual patient's diagnosis, treatment, medication, time, place, and plan. AI may extract, connect, summarize, and simplify recorded facts; it must not add a diagnosis, treatment choice, dose, appointment, or personal instruction that is not supported by those facts.
- Use the maintained knowledge catalog to explain general health topics. Each explanation must have a trusted source and a clear audience. Text comes first; images, video, audio, and documents may add help but cannot replace readable text. Knowledge does not decide what should happen to an individual patient.
- Keep each event and its history traceable to its source. A correction or new booking changes only affected current information; preserve unrelated history and clearly mark superseded information.
- Keep completed, waiting, scheduled, future, conditional, and patient-action states distinct. Never imply that a planned step has happened.
- Let a clinician review, correct, and confirm generated patient-facing content before publication. Do not make routine manual data entry part of the intended workflow.
- Show date-only records as dates. Interpret local times without an explicit timezone as `Europe/Helsinki`, using the event date's winter or summer offset.
- Support desktop web and mobile web from the same pathway data.

## Demo Cases

- **Influenza:** first contact, assessment, test order, sample, result, clinician review, patient communication, and follow-up.
- **Type 1 diabetes with diabetic-foot debridement:** ongoing diabetes care alongside an acute foot problem, investigations, admission, procedure, medicines, discharge, wound care, and follow-up.

These cases demonstrate shared modules, not separate disease-specific products. A new case should still produce a truthful general pathway from the records available, even when no matching education entry exists.

## Acceptance

### Records and updates

- Start from an empty case and deliver one source record per action. Also import an existing record history.
- Show the source, the facts it contributed, and the pathway changes supported by those facts.
- Keep a test order, sample collection, report arrival, clinician interpretation, and patient communication as separate events when the records distinguish them.
- For corrections, cancellations, and appointment changes, show what changed and why. The new current information must be clear; old information remains only as labeled history.
- The patient view changes only after clinician confirmation. Replaying the same confirmed event sequence produces the same pathway state.

### Patient understanding

At the important points in both cases, a person unfamiliar with medical terms should be able to tell from the patient page:

- what is happening now and what has already happened;
- the next action, including whether the patient must act or wait for a named service;
- the date and time, place, preparation, and responsible service when the records provide them;
- what a result or care step means, with a source-backed explanation;
- what changed after a new record, correction, or reschedule, and which earlier details no longer apply.

The page should reduce searching, remembering, and guessing. Use short everyday wording, clear status labels, stable page structure, readable contrast, and direct controls. Do not make a patient infer meaning from color, counts, raw identifiers, or a long timeline.

### Clinician and buyer walkthrough

- A clinician can compare current and proposed information, review its source, correct or reject a proposal, and confirm what will be shared.
- The buyer can start each case from the beginning, advance it step by step, and see the patient view change after each confirmation.
- Demonstrate at least one result update, one correction, one appointment change, and the type 1 diabetes procedure and recovery story.
- Check desktop and mobile patient views. Automated checks support this review but cannot establish that the pathway feels clear or reassuring to a patient.

## Patient Experience Reference

The current design principles and Finnish/NHS interface research are in [`patient-experience-direction-2026-11-10.md`](patient-experience-direction-2026-11-10.md). Case completeness and provenance requirements are in [`case-fidelity-standard.md`](case-fidelity-standard.md).
