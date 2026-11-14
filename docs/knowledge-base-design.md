# Knowledge base design

The knowledge library explains a recorded care step. It does not decide what happened to a patient, create a diagnosis, or add a prescription. Patient-specific facts, times, places, doses, appointments and clinician plans remain in the case records.

Patient-facing placement, reading order and interaction rules are defined in [the patient knowledge experience design](knowledge-patient-experience.md).

## What one entry contains

Each entry has a stable `explanationId` and version, a short patient-readable title and summary, intended audiences, stable `topicTags`/`conceptKeys`, supported pathway event types, source IDs, evidence excerpts, jurisdiction and language, review state, and `patientSpecificAdvice: false`.

The maintained body is kept for older clients. New clients can render `contentBlocks` in `displayOrder`:

- `text`: fixed editorial text;
- `image`: a local asset or a publisher URL with an accurate `altText` and caption;
- `video`: a publisher or hosted video, always with a transcript or a readable summary;
- `audio`: optional spoken version, with a text transcript;
- `document`: an official source or printable handout.

The first block must explain the point in words. Media enriches the explanation and never replaces it. A failed image or video request must leave the text and source link usable.

## Mapping to a pathway

The generator matches a stable concept or event type such as `test`, `test_result`, `procedure`, `medication_general`, `wound_care`, `rehabilitation`, `caregiver`, or `when_to_contact_service`. It does not select content from a disease-specific treatment template. A match means “this explains what this recorded item is”, not “this item should happen”.

### Data-driven matching, 2026-11-11

`pathway_generator/knowledge_matching.py` applies maintained rules without naming
diseases or knowledge entry IDs in its Python logic. The `1.3.0` explanation
catalogue holds the vocabulary and matching rules. Source-bound `concept_keys`
from extraction are matched first; `conceptAliases` maps ordinary medical matter
names for older extractions which do not contain concept keys. The matcher does
not search arbitrary details, source identifiers or the whole note: one booking
message can mention several other appointments.

Each entry may define a `matching` object. For example, routing metadata for a
new spirometry entry can be added as data:

```json
{
  "conceptKeys": ["spirometry"],
  "supportedEventTypes": ["test"],
  "matching": {
    "conceptsAny": ["spirometry"],
    "namePatterns": ["\\bspirometry\\b", "lung function test"],
    "activityTypes": ["test"],
    "placement": "activity",
    "priority": 20
  }
}
```

This is a routing example, not a new medical content entry. Actual text, evidence,
sources and media must be maintained in the normal entry fields.

Matching supports specific concepts or maintained name patterns, constrained by
activity type, fact type, stated status, audience and language. `contextConceptsAny`
can require explicitly recorded patient background: diabetes-related foot
information is not attached to an ordinary foot wound without that background.
`genericEvent: true` is an explicit choice for truly general information. A
specific MRI explanation is never selected solely because an activity is a test.

Placement is also data:

- `activity`: explain the relevant recorded matter.
- `first`: introduce the topic on its first relevant activity.
- `first_per_status`: introduce it when the recorded status first changes, for
  example from a possible diagnosis to a confirmed one.
- `report_representative`: attach to the displayed representative laboratory
  report instead of every component result.

The presentation layer performs cross-activity placement and deduplication;
`match_explanations()` itself selects IDs for one matter. Retired content,
different languages and patient-specific advice are excluded. A negative test
result can retain a general report explanation; a negated or refuted diagnosis
does not introduce disease information as a current diagnosis. No match returns
an empty list and never triggers generated medical education.

The older publisher-link catalogue retains its content and catalogue versions
to preserve the authored case references. Its routing metadata has a separate
`matchingVersion` and is included in `knowledge_signature()` together with the
explanation catalogue. That makes changes to either routing or multimedia
metadata visible to the generator without rewriting source case records.

## Maintaining an entry

1. Add or update the source and record its publisher, URL, language, jurisdiction, retrieval date and evidence excerpt.
2. Write a short, neutral explanation that is supported by the excerpt. Do not add an individual dose, diagnosis, appointment, or action that is not in the record.
3. Add audience and concept tags. Use `caregiver` when the same information is useful to a family member or professional carer; do not create a second disease pathway.
4. Add media only when it helps understanding. Record a useful alternative text; for video/audio include a transcript or summary.
5. Increase the entry version when the meaning or source changes. Retire old versions rather than silently replacing them.

The prototype catalogue is intentionally small: it covers the influenza and type 1 diabetes/diabetic-foot demonstrations. It is a demonstration of the structure, not a complete Finnish medical reference library.

## Optional demonstration videos

The `1.2.0` catalogue adds two real public YouTube videos. Their titles, publisher identities and thumbnails were checked against YouTube oEmbed metadata on 2026-11-11. The digest on a video source records that checked metadata, not a transcript or a review of every audiovisual statement.

- **What to expect during your MRI scan** — Bristol NHS Foundation Trust, English: <https://www.youtube.com/watch?v=V53X55On_Bg>
- **Mayo Clinic Minute: 5 steps to diabetic foot care** — Mayo Clinic, English: <https://www.youtube.com/watch?v=SulNOSMMNLY>

Each video has fixed title/publisher/language/summary, a YouTube watch URL, a `youtube-nocookie.com` embed URL, and a checked thumbnail URL. The video does not autoplay. The ordinary source link remains available if embedding is unavailable, and fixed text appears before the video. Compact cards show only the short explanation and an expansion control; media remains inside the expanded content.

The respiratory sampling video search found COVID-specific collection demonstrations, so no such video was added to the influenza explanation. This avoids presenting a different test's instructions as this patient's preparation.
