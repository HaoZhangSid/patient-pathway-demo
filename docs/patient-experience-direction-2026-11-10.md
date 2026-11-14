# Patient Experience Direction

This document records the patient-facing design principles and the market references behind them. It describes the desired experience, not the current completion status; see `patient-consistency-progress.md` for current status.

## Who The Page Is For

Design for someone who feels unwell or worried, reads slowly, may forget what a clinician said, and may not know medical terms. The page should join the pieces of care together so the patient does not have to search several sections, remember earlier details, or guess what to do.

The patient should be able to answer: what is happening now, what has happened, what should I do or wait for, when and where, who is responsible, and why is this step part of my care? Caregivers may also need relevant explanations and practical information, clearly identified for them.

## Patient Page

Keep the page structure familiar as the case changes. Give the most important current fact the clearest position, and adapt its content to the current event rather than stacking identical cards for every possible category.

1. **Current situation:** one plain sentence, such as “Your test result is ready. The doctor has not discussed it with you yet.”
2. **What to do now:** say whether the patient needs to act or wait. Name who will act next when the record says so.
3. **Next arrangement:** show the complete date and time, who calls or where to go, full location, preparation, and responsible service when known.
4. **Care today:** keep immediate care separate from a later appointment, a long-term condition, or an instruction that applies only under a condition.
5. **What has happened:** show meaningful completed events in everyday language. Do not substitute a count of records or fields for an explanation.
6. **More information and help:** offer fixed, source-backed explanations and a real contact action. Never show a contact button that cannot complete its stated action.

On a phone, put the current situation and the next action first. On a desktop, related details can sit side by side, but future appointments must not visually overpower what the patient should do today. Use stable labels and locations so patients do not need to relearn the page at each update.

## Words And Information

- Use short, direct sentences and familiar words. Explain a necessary medical term beside it.
- Distinguish a test result from a clinician's interpretation and diagnosis. Say plainly whether a report is ready and whether it has been discussed.
- Distinguish a medicine prescribed, a medicine given, and general care information. If a drug or dose is missing from the record, say that it is not recorded and how to ask the responsible service; never fill the gap by guessing.
- Do not invent a clock time, address, preparation, callback route, or expected result. Preserve uncertainty when the source is uncertain.
- After a correction or reschedule, put the new current information first, explain what changed, and label the old information as no longer active. Keep unrelated completed events unchanged.
- Keep source identifiers, raw fields, version details, and model language in the clinician workspace, not in the patient's main view.
- Use a calm, adult tone. No baby talk, unexplained abbreviations, alarmist language, or reassurance that the records cannot support.

## Visual Direction

The product should look like a clear healthcare service: calm, ordinary, trustworthy, and easy to scan. Do not make it look like a lifestyle or wellness marketing site.

- Use a light neutral background, white reading surfaces, dark high-contrast text, and a restrained blue/teal action color. Reserve green for completed states and red for genuine urgent warnings or errors. Color never carries meaning by itself.
- Use familiar sans-serif system fonts, clear headings, comfortable line height, and body text that remains readable on a phone. Avoid thin pale text, letter-spaced micro-labels, oversized decorative names, and large serif display headings.
- Prefer descriptive labels and icon-plus-text controls. A result, appointment, message, completed step, and waiting state should be recognizable without guessing from an icon.
- Keep important time, place, preparation, result, and responsibility visually prominent. Use motion sparingly; updates must not unexpectedly move the page or hide the information being read.
- Aim for touch targets of at least 48 CSS pixels and clear keyboard focus. Meet WCAG text contrast requirements where practical.

## Market References

The direction draws on publicly presented screens, not logged-in patient accounts. Store screenshots are selected by the product publisher and cannot establish the full quality of the real service.

| Product | Observed pattern | Useful lesson |
| --- | --- | --- |
| [Omapolku](https://apps.apple.com/fi/app/omapolku/id1513530507), HUS | A vertical care path, small tasks, and messages | Keep the care story continuous and make the current step understandable. |
| [Maisa](https://apps.apple.com/fi/app/maisa/id1412054160), Apotti | Appointment details, preparation, and results presented as distinct items | Make arrangements and new results concrete and actionable. |
| [OmaKanta](https://apps.apple.com/fi/app/omakanta/id6744238514), Kela | Restrained blue/teal styling and familiar lists | Keep the visual language calm and recognizable; the pathway must still connect separate records into a story. |
| [NHS App](https://apps.apple.com/gb/app/nhs-app/id1388411277), NHS Digital | Named tasks, readable text, and explicit links | Prefer clear action labels over icons or abstract categories. |

The [reference board](../artifacts/patient-ui-research-2026-11-10/reference-board.png) contains the observed screens. Source notes: [Nordic patient products](research/nordic-patient-ui-sources-2026-11-10.md) and [NHS patient interface](research/nhs-patient-ui-sources-2026-11-10.md). General patient explanations and their sources are documented in [the knowledge source review](research/patient-explanations-sources-2026-11-10.md).

This is a design direction for a fictional concept prototype. It is not a claim that the cited interfaces work the same way for every hospital or patient, nor a substitute for future patient research.
