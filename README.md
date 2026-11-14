# Visual Pathway for Patients

This repository contains an AI-assisted patient pathway generator that organizes existing care records, together with the project definition and source fixtures.

The active synthetic case set contains two drafts: adult influenza, and long-term type 1 diabetes with a diabetic-foot debridement episode. Both target the same completeness and evidence standard. Earlier pneumonia, cancer, cardiac-surgery and type 2 diabetes drafts are historical and are not part of the active set.

The current project understanding is documented in [docs/project-definition.md](docs/project-definition.md).

The draft clinical data model is documented in [docs/data-specification.md](docs/data-specification.md).

The [update and data-readiness contract](docs/pathway-updates-and-data-readiness.md) covers first-contact arrivals, historical import, corrections and cross-provider records. The [lifecycle packages](docs/lifecycle-fixture-format.md) supply isolated source-revision and delivery scenarios with separate expectations and fact ledgers. The runtime generator is in `pathway_generator/`; setup, architecture and verification are described in [the stage-one guide](docs/generator-stage-1.md).

Run the generator and its desktop/mobile inspection page:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn pathway_generator.app:app --host 0.0.0.0 --port 8782
```

Open the clinician workspace at <http://127.0.0.1:8782/clinician>. Open the matching patient page in a second browser tab: influenza at <http://127.0.0.1:8782/patient/syn-patient-flu-001>, or type 1 diabetes at <http://127.0.0.1:8782/patient/syn-patient-t1d-foot-001>. For another device on the same Wi-Fi, replace `127.0.0.1` with this computer's Wi-Fi IPv4 address. Both pages use the same server-side patient state. Server-only model configuration belongs in `.env.local`; see `.env.example`. The runtime extracts facts from original source records and links the fixed knowledge catalog. It never consumes authored expected pathways as input.

The clinician sidebar's **Try other records** opens a hearing-record example and a text/JSON file or pasted-text import. Both use the existing review and publish flow; imports create a separate record without overwriting either care story. The current import accepts source text/JSON up to 1MB, not PDF or a hospital-specific interface. See [the import contract](docs/record-import-contract.md) and [the completed development handoff](docs/pre-handoff-completion-2026-11-12.md).

This prototype is Finland-only. Source local clocks without an explicit timezone use `Europe/Helsinki`, with winter/summer time determined by the event date. Explicit UTC/offset instants are displayed in Finnish time. A date without a clock remains date-only.

The case fixture format and data checks are documented in [docs/case-fixture-template.md](docs/case-fixture-template.md).

Run the fixture checks from the repository root:

```powershell
python scripts/validate_fixtures.py
python scripts/validate_patient_views.py
python scripts/replay_fixtures.py
python scripts/validate_lifecycle_fixtures.py
python scripts/export_fhir_fixtures.py
python scripts/validate_knowledge_catalog.py
python -m unittest discover -s tests -v
```

The exporter writes one event-scoped FHIR R4 Bundle per input event under `data/fhir-r4/`. These bundles are useful for prototype integration tests; they have not been validated against the Finnish Base Profiles or an Apotti-specific profile.

`data/synthetic/` holds the authored source records, coverage ledgers and evaluation expectations. `data/fhir-r4/` holds derived hospital-input bundles; it excludes expected pathway answers and limits each update to information already received. Re-export after editing an active case.

Format 0.3 includes an authored patient-view expectation for every received update: current stage, next actions, displayed nodes and their exact sources. The patient-view checker tests delivery and time boundaries against the hospital inputs. These expectations are evaluation answers, not generated output, and must never be supplied to the generator.

The [two-case review](docs/two-case-data-review.md) records what was checked and what still blocks acceptance. A zero checker exit code means the technical checks passed; it does not mean clinical acceptance. The replay harness does not implement a pathway generator.

The current buyer walkthrough and patient-understanding preflight are recorded in [the Gate 4 demo script](docs/generator-stage-4-demo-script.md) and [the Gate 5 verification record](docs/generator-stage-5-verification.md). Gate 5 still requires an independent tester; the internal preflight is not a substitute for that check.

The [knowledge catalog](data/knowledge/catalog-v0.2.json) fixes source selection and entry versions. The selected content mode uses original publisher links with English labels and accurate source-language metadata. Pathway generation selects these links and does not generate or translate medical paragraphs.

Dataset revision `0.2.0-draft` adds actionable appointment and nursing instructions, complete fictional standby insulin prescriptions, fasting-night monitoring, and a separately recorded MRI device plan and handover. These additions are explicitly authored fictional records. The current adapter preserves clinical source text; it does not claim verified local hospital code mappings or a named hospital integration.

The prototype is an internal project tool and does not implement accounts, roles or permissions. Pathway visibility fields describe demo content only.
