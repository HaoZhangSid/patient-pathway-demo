# Agent Guidelines

## Non-Negotiable Case Standard

- Follow [the Case Fidelity and Completeness Standard](docs/case-fidelity-standard.md) for every active synthetic patient case. The current active set is two cases: type 1 diabetes with diabetic-foot debridement, and influenza. Both must meet the same acceptance gates; neither may be labeled compact, illustrative, or complete at a lower level of detail.
- Do not use passing JSON, replay, or export checks as proof that a case is complete or realistic. A case with missing pathway-relevant facts, weak source documents, or unresolved material clinical questions is not accepted.
- Judge completeness by source-to-pathway fact coverage and evidence traceability, never by matching line counts or adding filler. Record unknowns as unknown; never invent details to make a record look complete.
- Do not claim literal equivalence to a real hospital record or clinical validation unless the required named-system comparison and qualified review actually occurred. State limitations plainly.

## Product Demo Goal

- Before changing the pathway generator or its UI, read [the product demo goal and acceptance plan](docs/product-demo-plan.md). Treat it as the working product target; do not rely on chat history as the only specification.
- Treat [the fixed patient-consistency progress table](docs/patient-consistency-progress.md) as the only current status and next-task source. Dated plans and walkthroughs are evidence for their named work, not current instructions unless the progress table links them.
- Keep implementation work tied to the plan's phase gates. A passing test suite does not replace the patient-view walkthrough and buyer-demo acceptance checks.
- Record new ideas as open decisions before expanding scope. Do not silently replace the patient-friendly, step-by-step pathway experience with a developer inspection tool.

## Local Server And Test Data

- Run exactly one project server: port `8782`, bound to `0.0.0.0` so the user can open it on the same Wi-Fi. Clinician and patient pages use different paths on this same server.
- Never start a second project server on another port for testing, preview, parallel work, or an AI tester. Do not create a second browser-backed demo instance. Use the running `8782` service for the agreed walkthrough; use in-process tests with temporary databases for code checks.
- Before restarting the canonical server, tell the user in commentary and preserve its configured database. Do not switch its port or database to work around a conflict; find and stop the duplicate project service first.
- Do not save generated test databases, screenshots, reports, logs, or temporary scripts in the project. Use operating-system temporary storage and remove them when the test ends. Keep only authored source data, maintained knowledge assets, and the small set of current project specifications in the repository.
- The active server databases are configured in `.env.local`; do not delete them during output cleanup. Back them up before any operation that could affect them.

## Patient Experience Priority

- This product is Finland-only. Interpret local times without an explicit timezone using `Europe/Helsinki` and the event date's winter/summer offset; display explicit instants in Finnish time. Never invent a clock time for a date-only record.
- The primary agent owns patient understanding, useful information, and visual quality. Delegate technical verification to another AI where practical; do not make test counts the main progress report or proof of product quality.
- Design for someone who is unwell, anxious, unfamiliar with medicine, and slow to read. Reduce what they must search for, remember, or infer. Important times, places, preparation, results, and responsibilities belong in the visible patient experience.
- Ground substantial patient UI changes in actual comparable healthcare interfaces and the [patient experience direction](docs/patient-experience-direction-2026-11-10.md). A colour change alone does not solve the experience.

## Repository Hygiene

- The maintained project instructions are `AGENTS.md`, `README.md`, `docs/product-demo-plan.md`, `docs/patient-consistency-progress.md`, `docs/case-fidelity-standard.md`, `docs/case-fixture-template.md`, `docs/lifecycle-fixture-format.md`, `docs/record-import-contract.md`, `docs/patient-experience-direction-2026-11-10.md`, `docs/knowledge-base-design.md`, and `docs/knowledge-patient-experience.md`.
- Keep the linked Nordic/NHS interface research and `artifacts/patient-ui-research-2026-11-10/` as visual design references. Keep active synthetic/FHIR case inputs and maintained knowledge sources.
- Remove obsolete dated plans, completed handoff notes, test reports, output snapshots, and temporary databases after extracting any still-current decision into the maintained files above. Do not keep parallel copies of current status.

## Communication

- Use plain, natural Chinese when communicating with the user.
- Explain technical terms in everyday language the first time they appear.
- Avoid unexplained abbreviations, jargon, and overly formal wording.
- Lead with the practical answer, then add only the detail needed to make it clear.
- After each single-issue investigation, implementation, or acceptance session, update [the fixed six-item progress table](docs/patient-consistency-progress.md) and repeat the complete table in the final response. Keep its numbering and completed rows; distinguish planning completed, implementation completed, and independent patient-experience acceptance.
- Project documentation written or updated by the agent must be in Chinese. Keep code identifiers, API paths, JSON keys, source quotations, official product names, and patient-facing English fixture content unchanged when translation would alter their meaning.
