# Synthea FHIR R4 Spike

Research and test note: 2026-11-09.

## Purpose

Check whether Synthea can provide a small, repeatable FHIR R4 input for testing resource relationships and imports. This is a technical test only. Synthea output is not one of the two curated Finnish cases and is not evidence of Finnish care practice.

## Test Run

The official Synthea release was run locally with two patients and a fixed seed:

```powershell
java -jar synthea-with-dependencies.jar -p 2 -s 20261109 `
  --exporter.baseDirectory="<temporary-output-directory>" `
  --exporter.fhir.export=true Massachusetts
```

Synthea generated two patient-level FHIR R4 transaction Bundles. They contained 943 and 627 entries. Resource types included Patient, Encounter, Condition, Observation, DiagnosticReport, MedicationRequest, MedicationAdministration, Procedure, CarePlan, Provenance, and other resources. This is useful for exercising import parsing, references, and timeline handling. The run used Massachusetts and produced US-oriented demographics and terminology. Its configuration uses US Core 6.1.0, and the Patient resource declares the US Core Patient profile.

The official pre-generated FHIR sample archive was also inspected. It contained 114 patient Bundle files. It did not provide a suitable, documented type 1 diabetes plus diabetic-foot debridement case. Sample data should therefore not be selected as the source for the diabetes case.

The current official Synthea core modules do not include a ready-made type 1 diabetes, diabetic-foot ulcer, or debridement pathway. The metabolic-syndrome care modules focus on type 2 diabetes. The command line can set the number of people and random seed, but does not provide a simple option to select one diagnosis module. Creating a targeted story would require custom modules or another source and a separate clinical review.

## HAPI Check

The shared HAPI R4 test endpoint responded to read-only CapabilityStatement and Patient search requests. A sampled public-server Patient entry was tagged as having generated identity but real NHANES measurements, so the shared server must not be treated as a clean synthetic patient dataset.

The intended local HAPI import test was not completed. Docker Desktop was started, but its engine did not become available. A transaction Bundle sent to the shared public server was rejected with an error that its server does not support Synthea's conditional reference URLs. The request returned HTTP 400; no successful import or read-back was demonstrated. Do not describe this as a passing HAPI import test.

## What This Establishes

- Synthea can generate sizable, linked FHIR R4 transaction Bundles from a fixed seed.
- The output is suitable for a future ingestion and timeline-parsing test after the local HAPI environment is available.
- Synthea does not automatically produce the project's Finnish high-fidelity case. The two-patient run did not target or guarantee type 1 diabetes, a foot wound, or debridement.
- HAPI's shared public server is useful for read-only API exploration, but its contents and server behavior are not a substitute for a controlled local test server.
- The spike did not validate Finnish Base Profiles, Apotti profiles, clinical plausibility, or the project exporter.

## Diabetes Case Implication

The active diabetes case covers type 1 diabetes and a linked diabetic-foot wound episode. The earlier type 2 fixture has been archived as historical draft material. Its structure and audit workflow may be reusable, but its diagnosis, medication history, sources, and pathway were not relabeled as type 1 diabetes.

For a new type 1 diabetes and diabetic-foot debridement case, use Finnish clinical guidance to decide what the records need to establish, then write a separate synthetic source-document bundle and fact-coverage ledger. In particular, the records must support the wound assessment, circulation and infection findings, the clinician's reason and setting for debridement, the procedure and recovery, and follow-up. A debridement should not be added merely because a generic diabetes dataset contains a diabetes diagnosis.

Relevant starting sources:

- [Synthea source and run instructions](https://github.com/synthetichealth/synthea)
- [Synthea command-line options](https://github.com/synthetichealth/synthea/blob/master/src/main/java/App.java)
- [Synthea type 2 diabetes care module](https://github.com/synthetichealth/synthea/blob/master/src/main/resources/modules/metabolic_syndrome_care.json)
- [Synthea default configuration](https://github.com/synthetichealth/synthea/blob/master/src/main/resources/synthea.properties)
- [Synthea sample-data downloads](https://synthetichealth.github.io/downloads.html)
- [HAPI FHIR public test server](https://hapi.fhir.org/)
- [Finnish Käypä hoito: Diabetekseen liittyvät jalkaongelmat](https://www.kaypahoito.fi/hoi50079)
- [Finnish Käypä hoito: Insuliininpuutosdiabetes](https://www.kaypahoito.fi/hoi50116)
- [IWGDF 2023 diabetic-foot guidelines](https://iwgdfguidelines.org/guidelines-2023/)

## Next Technical Step

Start the local Docker engine, run a local HAPI FHIR server, then import one generated transaction Bundle and verify a Patient read plus an Observation search. Keep this technical fixture outside the two curated case fixtures. Only after the local import test works should the team decide whether a separate Synthea adapter or profile-validation test is useful.
