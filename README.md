# PathMate

PathMate turns hospital records into a care journey that patients can follow step by step on their phone. Each new record is organised by AI, checked by a clinician, and only then shown to the patient in plain words.

It is a concept prototype for Finland. All records are synthetic, it is not connected to any real hospital system, and it has not been clinically validated.

[![PathMate pitch video – click to watch on YouTube](https://img.youtube.com/vi/XHbnkt-NPlw/maxresdefault.jpg)](https://youtu.be/XHbnkt-NPlw)

- **Live demo:** <https://pathmate.129-151-208-3.nip.io/>
- **Pitch video:** <https://youtu.be/XHbnkt-NPlw> (click the image above)
- **User guide:** [English](https://pathmate.129-151-208-3.nip.io/help?lang=en) · [中文](https://pathmate.129-151-208-3.nip.io/help?lang=zh)

## Team

Built as a Demola project (*Visual Pathway for Patients*) by:

| Name | University |
|---|---|
| Hao Zhang | Häme University of Applied Sciences |
| Petra Soininen | LAB University of Applied Sciences |
| Xuan Yin | University of Jyväskylä |
| Shankar Barua | |

## What it does

- **Patient app** (`/patient/syn-patient-flu-001`): Home, Pathway, Learn, Contact and Profile pages for one synthetic patient, Marja, during a flu episode.
- **Clinician workspace** (`/clinician`): receive the next record, review the AI-prepared update, then publish it or keep the current patient page.
- **Journey review**: a read-only walk through all 10 steps, showing what the patient saw after each record arrived.
- **Languages**: English, plus Chinese, Arabic, Ukrainian and Bengali. Translations are checked automatically (numbers, negation, uncertainty, back-translation); sentences that fail stay in English. Journey review uses pre-generated translations.
- **AI assistant**: explains the patient's own published record in plain words. In journey review it answers only from the current step. It does not give medical advice.
- **Knowledge library** (`/knowledge`): curated patient explanations with sources, matched to care steps.

## How it works

FHIR R4 record → AI extracts facts and writes patient-friendly text → automatic checks → clinician review → published patient page.

Medical explanations come from the knowledge library, not from free AI text. Messages from the care team are shown word for word.

## Run locally

Requires Python 3.12.

```powershell
python -m pip install -r requirements.txt
copy .env.example .env.local   # then fill in the model API settings
python -m uvicorn pathway_generator.app:app --host 0.0.0.0 --port 8782
```

Open <http://127.0.0.1:8782/clinician> and <http://127.0.0.1:8782/patient/syn-patient-flu-001>. Clinician and patient pages run on the same single service.

### Configuration

| Variable | Purpose |
|---|---|
| `PATHWAY_API_BASE_URL`, `PATHWAY_API_KEY` | OpenAI-compatible model service |
| `PATHWAY_MODEL` | Main model for extraction and wording |
| `PATHWAY_SECOND_MODEL` | Optional second model that double-checks facts |
| `PATHWAY_TRANSLATION_MODEL` | Model for patient-page translations (defaults to `PATHWAY_MODEL`) |
| `PATHWAY_DATABASE`, `PATHWAY_KNOWLEDGE_ADMIN_DATABASE` | SQLite files for case data and the knowledge library |
| `PATHWAY_DEMO_ACCESS_USERNAME`, `PATHWAY_DEMO_ACCESS_PASSWORD` | Optional shared sign-in for the whole site; leave empty for open access |

Never commit keys or passwords. `/api/health` is always public.

## Repository layout

| Path | Contents |
|---|---|
| `pathway_generator/` | FastAPI app, extraction, checks, playback, translation, assistant |
| `pathway_generator/web/` | Clinician, patient and knowledge pages (plain JavaScript and CSS) |
| `data/synthetic/`, `data/fhir-r4/` | Synthetic case sources and derived FHIR R4 inputs |
| `data/knowledge/` | Knowledge library, phrase tables and patient term help |
| `tests/` | Python tests and front-end tests (`*.cjs`) |
| `docs/` | Case fidelity standard, fixture formats, deployment notes |

The influenza case is the maintained demo case. Type 1 diabetes inputs are still in the repository but are no longer maintained.

## Tests

Point both database variables at a temporary folder before running, so tests never touch your working database:

```powershell
$env:PATHWAY_DATABASE = "$env:TEMP\pathway-test\patient.sqlite3"
$env:PATHWAY_KNOWLEDGE_ADMIN_DATABASE = "$env:TEMP\pathway-test\knowledge.sqlite3"
python -B -m unittest discover -s tests
```

Front-end tests need `jsdom` (install it outside the repository and point `NODE_PATH` to it), then run `node --test tests/*.cjs`.

Passing tests do not prove that patients understand the pages; check the patient app itself as well.

## Project rules

Read [AGENTS.md](AGENTS.md) before changing the project, and check cases against the [case fidelity standard](docs/case-fidelity-standard.md). Deployment notes are in [docs/azure-demo-operation-manual.md](docs/azure-demo-operation-manual.md).
