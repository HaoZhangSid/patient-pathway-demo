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

## Patient Experience Priority

- This product is Finland-only. Interpret local times without an explicit timezone using `Europe/Helsinki` and the event date's winter/summer offset; display explicit instants in Finnish time. Never invent a clock time for a date-only record.
- The primary agent owns patient understanding, useful information, and visual quality. Delegate technical verification to another AI where practical; do not make test counts the main progress report or proof of product quality.
- Design for someone who is unwell, anxious, unfamiliar with medicine, and slow to read. Reduce what they must search for, remember, or infer. Important times, places, preparation, results, and responsibilities belong in the visible patient experience.
- Ground substantial patient UI changes in actual comparable healthcare interfaces and the [patient experience direction](docs/patient-experience-direction-2026-11-10.md). A colour change alone does not solve the experience.

## Communication

- Use plain, natural Chinese when communicating with the user.
- Explain technical terms in everyday language the first time they appear.
- Avoid unexplained abbreviations, jargon, and overly formal wording.
- Lead with the practical answer, then add only the detail needed to make it clear.
- After each single-issue investigation, implementation, or acceptance session, update [the fixed six-item progress table](docs/patient-consistency-progress.md) and repeat the complete table in the final response. Keep its numbering and completed rows; distinguish planning completed, implementation completed, and independent patient-experience acceptance.
