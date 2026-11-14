# Visual Pathway for Patients

This Finland-only prototype turns the two authored synthetic cases into a patient-friendly care pathway: influenza and type 1 diabetes with diabetic-foot debridement. It is not connected to a real hospital.

## Run

Install dependencies and start the single local service:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn pathway_generator.app:app --host 0.0.0.0 --port 8782
```

Open the clinician workspace at [http://127.0.0.1:8782/clinician](http://127.0.0.1:8782/clinician). Open a patient view in another tab on the same service:

- Influenza: [http://127.0.0.1:8782/patient/syn-patient-flu-001](http://127.0.0.1:8782/patient/syn-patient-flu-001)
- Type 1 diabetes: [http://127.0.0.1:8782/patient/syn-patient-t1d-foot-001](http://127.0.0.1:8782/patient/syn-patient-t1d-foot-001)

For another device on the same Wi-Fi, replace `127.0.0.1` with this computer's Wi-Fi IPv4 address. Do not start another port for previews or tests. Keep the service configuration in `.env.local`; see `.env.example`.

There is deliberately one running service. The clinician and patient pages are different paths on that service and share the same confirmed case state, so opening both pages does not require two servers. Extra ports were only created during earlier isolated checks; they are not part of the product workflow and must not be started again.

The patient and clinician pages use the same server-side data. New source records go through extraction, clinician review and publication before they appear in the patient view. Medical explanations come from the maintained knowledge catalog.

## Project Rules

Read [AGENTS.md](AGENTS.md) for the active case standard, product target, patient experience priorities, single-server rule and repository cleanup policy. The [product demo plan](docs/product-demo-plan.md) defines acceptance gates. The [patient consistency progress table](docs/patient-consistency-progress.md) is the sole current status and next-task record.

Active synthetic inputs are under `data/synthetic/`; derived FHIR R4 input bundles are under `data/fhir-r4/`; maintained knowledge content is under `data/knowledge/`. Never provide authored expected pathways or evaluation answers to the generator.

## Checks

Run code checks in-process; they must not start another web server:

```powershell
python -m unittest discover -s tests -v
python scripts/validate_fixtures.py
python scripts/validate_patient_views.py
python scripts/validate_lifecycle_fixtures.py
python scripts/export_fhir_fixtures.py
python scripts/validate_knowledge_catalog.py
```

Passing code checks do not mean that a patient can understand the result. The walkthrough gates in the product demo plan still apply.
