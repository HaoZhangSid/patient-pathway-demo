# FHIR Tooling Assessment

Research note dated 2026-11-05. This compares tools that may help the prototype; it does not select a production integration architecture.

## Decision Summary

- **Synthea:** useful for generating extra synthetic FHIR patients to test resource relationships, imports, search, pagination, and timeline handling. Do not use its US-oriented output as one of the two Finnish high-fidelity cases.
- **HAPI FHIR:** useful later as a local FHIR server and validator target for synthetic-data integration tests. It is infrastructure, not a source of patient records or Finnish clinical knowledge.
- **SMART on FHIR:** directly relevant to future application launch and authorization testing, especially for an Apotti/Epic integration. It does not define clinical data or grant access by itself.
- **MIMIC-IV:** not recommended for current prototype work. It is a real, access-controlled US research dataset with strict terms, not a free source of cases to copy or rewrite.
- **Apotti Online Sandbox:** the closest identified test environment for Finnish-style Apotti data. Access requires joining the Apotti ecosystem and having a non-production client ID loaded by Apotti.

## What Each Tool Does

| Tool | What it is | Useful for this project | Important limit |
| --- | --- | --- | --- |
| HAPI FHIR | Java FHIR library and server implementations. Its JPA Server Starter can run a local FHIR REST server. | Test whether exported FHIR resources can be stored, read, searched, and validated. | Does not create realistic patient cases. Finnish profiles and terminology must be supplied separately. The starter documents that it has no security implementation by default; keep it local and synthetic-only unless separately secured. |
| Synthea | Open-source synthetic patient population simulator with longitudinal conditions, encounters, observations, medications, procedures, and FHIR exports including R4. | Generate additional, repeatable test data for ingestion, links between resources, duplicate handling, and timeline parsing. | Defaults are US-oriented (including Massachusetts demographic defaults and US Core configuration). Its current core modules do not supply the project's type 1 diabetes with diabetic-foot debridement story. Its output is not a substitute for the two curated Finnish cases. |
| MIMIC-IV | Real, de-identified hospital, ICU, and emergency research data from Beth Israel Deaconess Medical Center in Boston. The main dataset is organized as relational tables, not native FHIR Bundles. Free-text notes are in the separate MIMIC-IV-Note dataset. | Potentially useful for an approved, controlled research study of US clinical text processing. | Requires PhysioNet credentialing, human-subjects training, and a separate data-use agreement. The agreement restricts use to scientific research and prohibits sharing access; derived data are treated as sensitive. It is not Finnish, and its records must not be copied or rewritten into our synthetic cases. |
| SMART on FHIR | HL7 implementation guide for OAuth 2.0-based authorization and app launch against FHIR systems. It supports standalone and EHR launch patterns and can pass authorized context such as a selected patient. | Test how our application would be launched and granted scoped access by a FHIR system. This is relevant to future Apotti/Epic integration. | It is not a data format, server, or dataset. It does not provide records or override the server's access rules. SMART Health IT's Launcher is a separate public test tool, not a Finnish hospital environment. |
| Apotti Online Sandbox | Apotti's test environment, based on its training environment and populated with synthetic Finnish patient/client data. | Best identified target for testing an Apotti-specific FHIR connection when the product is ready. | Requires an ecosystem discussion and Apotti to load the non-production Epic Client ID. Initial instructions describe standalone launch; embedded Apotti/Maisa integration has separate conditions. Sandbox access is not production access. |

## What This Means for the Data Model

FHIR supplies resource structures and exchange behavior, but JSON alone does not make two systems understand the same clinical meaning. Resource profiles, terminology systems and versions, references, status, time precision, and local workflow rules still matter. For example, a prescription order, a medication administration, a dispensing event, and a patient's report of taking a medicine are different facts and should not be collapsed into one generic medication record.

Finland is not already uniformly storing all patient documents as FHIR. Kanta says CDA R2 is still commonly used for Finnish patient documents while FHIR is being introduced in phases. Therefore Synthea or a generic SMART test server can test FHIR mechanics, but cannot demonstrate compatibility with Kanta or a Finnish hospital. Record the FHIR release and Finnish profile package used by each future test.

## Recommended Use Order

1. Finish and review the two active Finnish synthetic cases under the shared completeness standard before using another generator to add volume.
2. A two-patient Synthea generation spike has been completed. Local HAPI import remains unverified because the Docker engine did not start; see [Synthea FHIR R4 Spike](synthea-fhir-spike.md). Retry the local import only after the local server is available.
3. Separately try the SMART App Launcher to learn the authorization and launch flow. Treat it only as a generic developer test.
4. When the product can explain its required data and workflow, contact Apotti about its ecosystem and Online Sandbox. Test against Apotti's Finnish synthetic data rather than assuming the generic tools are equivalent.
5. Do not start MIMIC-IV access for the current synthetic-case task. Reconsider it only for a clearly defined research question after confirming that the project's purpose, every user's access, and any processing service comply with the dataset agreement.

## Official Sources

- [HAPI FHIR documentation](https://hapifhir.io/hapi-fhir/docs/)
- [HAPI FHIR JPA Server Starter](https://github.com/hapifhir/hapi-fhir-jpaserver-starter)
- [HAPI FHIR Instance Validator](https://hapifhir.io/hapi-fhir/docs/validation/instance_validator.html)
- [Synthea repository](https://github.com/synthetichealth/synthea)
- [Synthea website](https://synthetichealth.github.io/synthea/)
- [Synthea default configuration](https://raw.githubusercontent.com/synthetichealth/synthea/master/src/main/resources/synthea.properties)
- [MIMIC-IV v3.1](https://physionet.org/content/mimiciv/3.1/)
- [MIMIC-IV-Note v2.2](https://physionet.org/content/mimic-iv-note/2.2/)
- [PhysioNet access requirements](https://mimic.mit.edu/docs/faq/how-to-get-access.html)
- [MIMIC-IV data-use agreement](https://physionet.org/content/mimiciv/view-license/3.1/)
- [SMART App Launch 2.2.0](https://hl7.org/fhir/smart-app-launch/)
- [SMART Health IT developer resources](https://docs.smarthealthit.org/)
- [SMART App Launcher](https://launch.smarthealthit.org/)
- [Kanta: FHIR Technology and Kanta](https://www.kanta.fi/en/system-developers/fhir-technology-and-kanta)
- [Apotti ecosystem and Sandbox instructions](https://www.apotti.fi/en/the-apotti-ecosystem/)
