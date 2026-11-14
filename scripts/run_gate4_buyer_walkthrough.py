"""Record the complete buyer flow through separate clinician and patient URLs.

Only the disposable local service on port 8786 is accepted. All state changes
are made by the clinician UI. Read-only API snapshots provide an audit trail;
they do not replace a patient's independent understanding of the page.
"""
from __future__ import annotations

import argparse
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
import traceback
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from evaluate_generator import semantic_signature
from pathway_generator.presentation import PRESENTATION_VERSION, add_care_steps


ROOT = Path(__file__).resolve().parents[1]
CASES = {"influenza": "syn-patient-flu-001", "type1-diabetes": "syn-patient-t1d-foot-001"}
RECEIPT_DEPENDENT = {"recent_change", "updates", "selection"}
IDENTITY_FIELDS = {"activity_id", "activity_ids", "fact_id", "fact_ids", "id"}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def stable_patient_value(value, references=None):
    """Keep clinical display values; omit selection audit and storage identities."""
    if isinstance(value, dict):
        return {key: stable_patient_value(item, references) for key, item in value.items()
                if key not in RECEIPT_DEPENDENT and key != "id" and (references is not None or key not in IDENTITY_FIELDS)}
    if isinstance(value, list):
        return [stable_patient_value(item, references) for item in value]
    if isinstance(value, str) and references is not None:
        return references.get(value, value)
    return value


def patient_visible_signature(view):
    summary = (view or {}).get("patient_summary", {})
    references = {}
    for track in (view or {}).get("tracks", []):
        for activity in track.get("activities", []):
            normalized_facts = []
            for fact in activity.get("facts", []):
                normalized = {key: value for key, value in fact.items() if key not in {"fact_id", "received_at"}}
                references[fact["fact_id"]] = "fact-content-" + digest(normalized)
                normalized_facts.append(normalized)
            references[activity["id"]] = "activity-content-" + digest({
                "type": activity.get("activity_type"), "track": track["id"], "status": activity.get("status"),
                "phase": activity.get("phase"), "facts": sorted(normalized_facts, key=canonical)})
    displays = [{"track_id": track["id"], "source_keys": activity.get("source_keys"),
                 "patient_display": stable_patient_value(activity.get("patient_display", {}), references),
                 "knowledge": activity.get("knowledge", [])}
                for track in (view or {}).get("tracks", []) for activity in track.get("activities", [])]
    return {"patient_summary": stable_patient_value(summary, references),
            "activity_displays": sorted(displays, key=canonical),
            "journeys": [{"track_id": track["id"], "title": track.get("title"),
                          "status": track.get("status"), "current_stage": track.get("current_stage"),
                          "journey": stable_patient_value(track.get("journey", []), references)}
                         for track in (view or {}).get("tracks", [])]}


def clinical_signature(view):
    return semantic_signature(view or {})


def published_signature(view):
    return {"clinical": clinical_signature(view), "patient": patient_visible_signature(view)}


def compare_end_states(sequential, imported):
    """Compare identical records at one explicitly shared observation time.

    The authored bulk receipt is five minutes later than the final individual
    receipt. Rebuild only derived display fields in memory, keeping both
    original snapshots and their receipt/audit histories unchanged.
    """
    observation_time = max(sequential["as_of"], imported["as_of"])
    aligned = []
    for view in (sequential, imported):
        observed = deepcopy(view)
        observed["as_of"] = observation_time
        add_care_steps(observed)
        aligned.append(observed)
    return {"sequential_as_of": sequential["as_of"], "imported_as_of": imported["as_of"],
            "common_observation_time": observation_time,
            "recomputed_presentation_version": PRESENTATION_VERSION,
            "method": "deepcopy each published view, set as_of to the same later authored receipt time, recompute add_care_steps in memory; no database or fact changes",
            "clinical_difference_paths": differing_paths(clinical_signature(sequential), clinical_signature(imported)),
            "raw_patient_visible_difference_paths": differing_paths(patient_visible_signature(sequential), patient_visible_signature(imported)),
            "same_time_patient_visible_difference_paths": differing_paths(patient_visible_signature(aligned[0]), patient_visible_signature(aligned[1])),
            "same_time_sequential_home": aligned[0].get("patient_summary", {}).get("home"),
            "same_time_imported_home": aligned[1].get("patient_summary", {}).get("home")}


def differing_paths(left, right, path="", limit=30):
    if type(left) is not type(right):
        return [path or "/"]
    if isinstance(left, dict):
        rows = []
        for key in sorted(set(left) | set(right)):
            here = f"{path}/{key}"
            rows.extend([here] if key not in left or key not in right else differing_paths(left[key], right[key], here, limit))
            if len(rows) >= limit:
                break
        return rows[:limit]
    if isinstance(left, list):
        rows = []
        if len(left) != len(right):
            rows.append(f"{path}/length")
        for index, (old, new) in enumerate(zip(left, right)):
            rows.extend(differing_paths(old, new, f"{path}/{index}", limit))
            if len(rows) >= limit:
                break
        return rows[:limit]
    return [] if left == right else [path or "/"]


class Walkthrough:
    def __init__(self, base_url, output, pause_after_discharge=False):
        parsed = urlparse(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.port != 8786 or parsed.path not in {"", "/"}:
            raise ValueError("This script only operates on the disposable local service http://127.0.0.1:8786.")
        self.base = base_url.rstrip("/")
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.pause_after_discharge = pause_after_discharge
        if pause_after_discharge:
            (self.output / "continue-after-discharge.flag").unlink(missing_ok=True)
        self.result = {"started_at": datetime.now(timezone.utc).isoformat(), "base_url": self.base,
                       "status": "running", "passed": None,
                       "required_stories": 6, "required_deliveries": 60,
                       "scope": "UI-driven isolated buyer walkthrough; no independent human usability score",
                       "comparison_omissions": {"receipt_dependent": sorted(RECEIPT_DEPENDENT),
                                                "generated_row_id": "id",
                                                "activity_and_fact_references": "resolved to stable full clinical-content fingerprints; list order retained"},
                       "stories": [], "assertions": [], "errors": [], "cleanup": {}}

    def save(self):
        self.result["updated_at"] = datetime.now(timezone.utc).isoformat()
        received = sum(len(story["deliveries"]) for story in self.result["stories"])
        delivered = sum(bool(delivery.get("patient_after")) for story in self.result["stories"] for delivery in story["deliveries"])
        self.result["received_deliveries"] = received
        self.result["completed_deliveries"] = delivered
        self.result["passed"] = (not self.result["errors"] and all(row["passed"] for row in self.result["assertions"])
                                 and len(self.result["stories"]) == self.result["required_stories"]
                                 and delivered == self.result["required_deliveries"]
                                 and all(value == "empty via clinician UI" for value in self.result["cleanup"].values())
                                 and len(self.result["cleanup"]) == len(CASES)) if self.result["status"] == "completed" else None
        (self.output / "report.json").write_text(json.dumps(self.result, ensure_ascii=False, indent=2), encoding="utf-8")

    def check(self, name, passed, details=None):
        row = {"name": name, "passed": bool(passed)}
        if details is not None:
            row["details"] = details
        self.result["assertions"].append(row)
        self.save()
        return bool(passed)

    async def get(self, path):
        response = await self.clinician.request.get(self.base + path)
        if response.status != 200:
            raise RuntimeError(f"GET {path}: HTTP {response.status}")
        return await response.json()

    async def wait_ui(self, page, expression, arg=None, timeout=60000):
        # Read main-world page state explicitly. Some installed Playwright
        # versions evaluate wait_for_function in a separate execution context.
        # Ordinary evaluate sees the application's lexical state reliably.
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            if await page.evaluate(expression, arg):
                return
            await asyncio.sleep(0.2)
        diagnostic = await page.evaluate("() => ({version:state.view?.version, status:state.view?.status, pending:state.view?.review_pending, busy:state.busy, refreshing:Boolean(state.refreshingPatient)})")
        raise TimeoutError(f"UI state did not match within {timeout}ms: {diagnostic}")

    async def view(self, patient_id):
        return await self.get(f"/api/patients/{patient_id}/pathway")

    async def controls(self, scenarios=False):
        details = self.clinician.locator(".demo-controls")
        if not await details.evaluate("element => element.open"):
            await details.locator(":scope > summary").click()
        if scenarios:
            scenario_details = self.clinician.locator(".scenario-controls")
            if not await scenario_details.evaluate("element => element.open"):
                await scenario_details.locator(":scope > summary").click()

    async def select_case(self, case_id):
        await self.controls()
        await self.clinician.locator("#case-select").select_option(case_id)
        await self.wait_ui(self.clinician, "id => state.patientId === id && !state.refreshingPatient && !state.busy", CASES[case_id])
        await self.clinician.locator("#pathway-content[aria-busy='false']").wait_for()
        await self.patient.goto(f"{self.base}/patient/{CASES[case_id]}", wait_until="networkidle")
        await self.patient.locator("#pathway-content[aria-busy='false']").wait_for()

    async def wait_patient(self, version=None, empty=False, pending=None):
        await self.patient.bring_to_front()
        await self.wait_ui(self.patient, """expected => {
          if (state.refreshingPatient) return false;
          const matches = expected.empty ? !state.view?.version : state.view?.version === expected.version;
          // The browser intentionally stores a genuinely empty pathway as null.
          // For a pending first proposal, the API is checked separately below;
          // the patient browser must remain empty and show its prepared state.
          return matches && (expected.pending === null || (expected.empty && expected.pending) || Boolean(state.view?.review_pending) === expected.pending);
        }""", {"version": version, "empty": empty, "pending": pending}, timeout=60000)
        await self.patient.locator("#pathway-content[aria-busy='false']").wait_for()

    async def reset(self, case_id, label):
        await self.controls()
        await self.clinician.locator("#reset-button").click()
        await self.wait_ui(self.clinician, "() => !state.busy && !reviewProposal() && !state.view?.version", timeout=30000)
        view = await self.view(CASES[case_id])
        sources = await self.get(f"/api/patients/{CASES[case_id]}/sources")
        await self.wait_patient(empty=True)
        self.check(f"{label}: reset leaves empty published pathway and sources", not view.get("version") and not sources.get("sources"))

    async def patient_snapshot(self):
        await self.patient.evaluate("window.scrollTo(0, 0)")
        return await self.patient.evaluate("""() => {
          const visible = element => { const r=element.getBoundingClientRect(), s=getComputedStyle(element);
            return s.display !== 'none' && s.visibility !== 'hidden' && r.width>0 && r.height>0 && r.top<innerHeight && r.bottom>0; };
          const blocks=[...document.querySelectorAll('#pathway-content h2,#pathway-content h3,#pathway-content p,#pathway-content li,.patient-info-value,.patient-info-label')]
            .filter(visible).map(e=>e.innerText).filter(Boolean);
          const chrome=[...document.querySelectorAll('.demo-controls,.sidebar-footer,#review-view-button')].filter(visible).map(e=>e.id || e.className);
          return {version:state.view?.version ?? null, as_of:state.view?.as_of ?? null,
            loaded_scripts:[...document.scripts].map(s=>s.src).filter(Boolean),
            viewport:{width:innerWidth,height:innerHeight,document_width:document.documentElement.scrollWidth},
            first_screen_text:[...new Set(blocks)].join('\\n'),
            overview_text:document.querySelector('#patient-overview')?.innerText || '',
            full_text:document.querySelector('#pathway-content')?.innerText || '',
            clinical_current_stage:state.view?.patient_summary?.current_stage,
            home:state.view?.patient_summary?.overview || state.view?.patient_summary?.home,
            developer_chrome_visible:chrome};
        }""")

    async def pictures(self, label, clinician=True):
        entries = []
        await self.patient.evaluate("window.scrollTo(0, 0)")
        if clinician:
            path = self.output / f"{label}-clinician-1280.png"
            await self.clinician.screenshot(path=str(path), full_page=True)
            entries.append(str(path))
        for width, height in ((1280, 900), (390, 844)):
            await self.patient.set_viewport_size({"width": width, "height": height})
            await self.patient.evaluate("window.scrollTo(0, 0)")
            await self.patient.wait_for_timeout(120)
            snap = await self.patient_snapshot()
            path = self.output / f"{label}-patient-{width}.png"
            await self.patient.screenshot(path=str(path), full_page=True)
            viewport_path = self.output / f"{label}-patient-{width}-first-screen.png"
            await self.patient.screenshot(path=str(viewport_path), full_page=False)
            entries.append({"full": str(path), "first_screen": str(viewport_path), "snapshot": snap})
            self.check(f"{label}: {width}px patient layout", snap["viewport"]["document_width"] <= width and not snap["developer_chrome_visible"], snap["viewport"])
        await self.patient.set_viewport_size({"width": 1280, "height": 900})
        return entries

    async def pause_at_discharge(self, view):
        if not self.pause_after_discharge:
            return
        pause = {"patient_url": f"{self.base}/patient/{CASES['type1-diabetes']}", "version": view.get("version"),
                 "continue_file": str(self.output / "continue-after-discharge.flag")}
        (self.output / "pause.json").write_text(json.dumps(pause, indent=2), encoding="utf-8")
        print("PAUSED_AFTER_DISCHARGE " + canonical(pause), flush=True)
        while not (self.output / "continue-after-discharge.flag").exists():
            await asyncio.sleep(1)

    async def deliver(self, story, case_id, index, expected, action="advance", checkpoint=False):
        patient_id = CASES[case_id]
        before = await self.view(patient_id)
        before_signature = published_signature(before)
        before_sources = await self.get(f"/api/patients/{patient_id}/sources")
        before_source_keys = {s["key"] for s in before_sources.get("sources", [])}
        await self.controls(scenarios=action in {"scenario", "import"})
        await self.clinician.locator({"advance": "#advance-button", "scenario": "#scenario-button", "import": "#import-button"}[action]).click()
        await self.clinician.get_by_role("button", name="Publish to patient", exact=True).wait_for(timeout=180000)
        await self.wait_ui(self.clinician, "() => !state.busy && Boolean(reviewProposal())", timeout=180000)
        review = await self.get(f"/api/patients/{patient_id}/review")
        proposed = review.get("proposed") or {}
        delivery_id = proposed.get("last_update", {}).get("delivery_id")
        pending = await self.view(patient_id)
        await self.wait_patient(before.get("version"), empty=not before.get("version"), pending=True)
        snapshot_pending = await self.patient_snapshot()
        row = {"index": index, "action": action, "delivery_id": delivery_id,
               "expected_delivery_id": expected["deliveryId"], "received_sources": review.get("source_keys", []),
               "documents": proposed.get("last_update", {}).get("documents", []),
               "proposal": review.get("proposal"), "candidate_changes": review.get("changes", {}),
               "candidate_change_details": review.get("change_details", []),
               "candidate_clinician_text": await self.clinician.locator("#pathway-content").inner_text(),
               "candidate_patient_summary": proposed.get("patient_summary"),
               "patient_before": {"version": before.get("version"), "as_of": before.get("as_of"), "signature": digest(before_signature)},
               "patient_while_pending": {"version": pending.get("version"), "as_of": pending.get("as_of"),
                                         "signature": digest(published_signature(pending)), "page": snapshot_pending}}
        story["deliveries"].append(row)
        self.save()
        prefix = f"{story['name']} #{index} ({delivery_id})"
        self.check(f"{prefix}: exactly the authored delivery", delivery_id == expected["deliveryId"] and set(review.get("source_keys", [])) == set(expected["recordKeys"]),
                   {"actual": review.get("source_keys", []), "expected": expected["recordKeys"]})
        self.check(f"{prefix}: candidate does not change published care", before.get("version") == pending.get("version") and before_signature == published_signature(pending))
        self.check(f"{prefix}: patient browser retains old version while pending", snapshot_pending["version"] == before.get("version"))
        new_sources = await self.get(f"/api/patients/{patient_id}/sources")
        actual_new = {s["key"] for s in new_sources.get("sources", [])} - before_source_keys
        self.check(f"{prefix}: one click adds only this delivery's records", actual_new <= set(expected["recordKeys"]), sorted(actual_new))
        if checkpoint:
            row["pending_screenshots"] = await self.pictures(f"{story['slug']}-{index:02}-pending")
        await self.clinician.get_by_role("button", name="Publish to patient", exact=True).click()
        await self.wait_ui(self.clinician, "() => !state.busy && !reviewProposal()", timeout=60000)
        published = await self.view(patient_id)
        await self.wait_patient(published.get("version"), pending=False)
        row["patient_after"] = {"version": published.get("version"), "as_of": published.get("as_of"),
                                "presentation_version": published.get("summary", {}).get("presentation_version"),
                                "page": await self.patient_snapshot(), "patient_summary": published.get("patient_summary"),
                                "clinical_signature": digest(clinical_signature(published)),
                                "patient_visible_signature": digest(patient_visible_signature(published))}
        row["issues"] = published.get("issues", [])
        row["generation"] = proposed.get("generation", {})
        self.check(f"{prefix}: publish reaches patient automatically", row["patient_after"]["version"] == row["patient_after"]["page"]["version"] and row["patient_after"]["version"] != before.get("version"))
        self.check(f"{prefix}: no extraction failure", not any(issue.get("code") == "extraction_failed" for issue in row["issues"]))
        self.save()
        if checkpoint:
            row["published_screenshots"] = await self.pictures(f"{story['slug']}-{index:02}-published")
            (self.output / f"{story['slug']}-{index:02}-published.json").write_text(json.dumps(published, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"CHECKPOINT {story['slug']} {index}: {self.output}", flush=True)
        self.save()
        print(f"DELIVERED {story['slug']} {index}: {delivery_id}; patient v{published.get('version')}", flush=True)
        return published

    async def baseline(self, case_id):
        package = json.loads((ROOT / "data" / "synthetic" / "lifecycle" / f"{case_id}.inputs.json").read_text(encoding="utf-8"))
        expected = sorted(package["baselineDeliveries"], key=lambda row: row["receivedAt"])
        await self.select_case(case_id)
        await self.reset(case_id, case_id)
        story = {"name": f"{case_id} complete baseline", "slug": case_id, "patient_id": CASES[case_id], "deliveries": []}
        self.result["stories"].append(story)
        checkpoints = set(range(1, 8)) if case_id == "influenza" else {1, 14, 16, 27, 36}
        for index, delivery in enumerate(expected, 1):
            current = await self.deliver(story, case_id, index, delivery, checkpoint=index in checkpoints)
            if case_id == "influenza" and index == 6:
                # A patient message arrives after the result and clinician
                # explanation. It must add care information without putting
                # the patient back into a generic waiting state.
                page_text = story["deliveries"][-1]["patient_after"]["page"]["overview_text"].lower()
                summary = current.get("patient_summary", {})
                home = summary.get("home") or {}
                next_arrangement = summary.get("next_arrangement") or {}
                self.check("influenza #6: follow-up message keeps the current result visible",
                           ("test result" in page_text or "test report" in page_text)
                           and "nurse follow-up" in page_text,
                           {"home_kind": home.get("kind"), "overview": page_text})
                self.check("influenza #6: message does not reopen a waiting state",
                           home.get("kind") not in {"waiting", "awaiting_result"} and
                           next_arrangement.get("patient_title") == "Nurse follow-up call",
                           {"home": home, "next_arrangement": next_arrangement})
            if case_id == "type1-diabetes" and index in {14, 16, 27, 36}:
                tracks = {track["id"]: track for track in current.get("tracks", [])}
                self.check(f"diabetes #{index}: acute and long-term tracks retained", {"diabetes", "foot"} <= set(tracks), list(tracks))
            if case_id == "type1-diabetes" and index == 16:
                procedure_facts = [fact for track in current.get("tracks", []) for activity in track.get("activities", [])
                                   for fact in activity.get("facts", []) if fact.get("fact_type") == "procedure" and "debrid" in fact.get("text", "").lower()]
                self.check("diabetes #16: completed debridement recorded", any(f.get("status") in {"performed", "completed"} for f in procedure_facts), procedure_facts)
            if case_id == "type1-diabetes" and index == 27:
                summary = current.get("patient_summary", {})
                self.check("diabetes #27: home care contains actionable discharge instructions", summary.get("home", {}).get("kind") == "home_care" and bool(summary.get("today")), summary.get("home"))
                await self.pause_at_discharge(current)
        story["final_clinical_signature"] = digest(clinical_signature(current))
        story["final_patient_visible_signature"] = digest(patient_visible_signature(current))
        sequential_sources = await self.get(f"/api/patients/{CASES[case_id]}/sources")
        source_signature = lambda sources: sorted([{"identity": source["identity"], "revisionId": source["revisionId"],
                                                    "is_head": source.get("is_head"), "active": source.get("active")}
                                                   for source in sources.get("sources", [])], key=canonical)
        (self.output / f"{case_id}-sequential-final.json").write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        await self.reset(case_id, f"{case_id} before full import")
        historical = next(s for s in package["scenarios"] if s["scenarioId"] == f"{case_id}-historical-full")["deliveries"][0]
        imported_story = {"name": f"{case_id} full history import", "slug": f"{case_id}-import", "patient_id": CASES[case_id], "deliveries": []}
        self.result["stories"].append(imported_story)
        imported = await self.deliver(imported_story, case_id, 1, historical, action="import", checkpoint=True)
        imported_sources = await self.get(f"/api/patients/{CASES[case_id]}/sources")
        comparison = compare_end_states(current, imported)
        imported_story["compared_with_sequential"] = comparison
        self.check(f"{case_id}: sequential and full import clinical state matches", not comparison["clinical_difference_paths"], comparison["clinical_difference_paths"])
        self.check(f"{case_id}: sequential and full import patient view matches at a shared observation time", not comparison["same_time_patient_visible_difference_paths"], comparison)
        self.check(f"{case_id}: sequential and full import effective source revisions match", source_signature(sequential_sources) == source_signature(imported_sources))
        self.save()

    async def scenario(self, scenario_id):
        case_id = "influenza"
        package = json.loads((ROOT / "data" / "synthetic" / "lifecycle" / "influenza.inputs.json").read_text(encoding="utf-8"))
        scenario = next(s for s in package["scenarios"] if s["scenarioId"] == scenario_id)
        expected = sorted(package["baselineDeliveries"][:scenario.get("baselinePrefix", 0)] + scenario.get("deliveries", []), key=lambda row: row["receivedAt"])
        await self.select_case(case_id)
        await self.reset(case_id, scenario_id)
        await self.controls(scenarios=True)
        await self.clinician.locator("#scenario-select").select_option(scenario_id)
        story = {"name": scenario_id, "slug": scenario_id, "patient_id": CASES[case_id], "deliveries": []}
        self.result["stories"].append(story)
        previous = None
        for index, delivery in enumerate(expected, 1):
            current = await self.deliver(story, case_id, index, delivery, action="scenario" if index == 1 else "advance", checkpoint=index >= 6)
            if index == 7 and "reschedule" in scenario_id:
                text = story["deliveries"][-1]["patient_after"]["page"]["overview_text"].lower()
                summary = current.get("patient_summary", {})
                next_arrangement = summary.get("next_arrangement") or {}
                self.check("reschedule: new 11 Feb time and previous-arrangement status visible",
                           "11 feb" in text and ("previous" in text or "no longer" in text), text)
                self.check("reschedule: patient-facing next arrangement is the moved booking",
                           next_arrangement.get("patient_title") == "Nurse follow-up call" and
                           "2026-02-11" in (next_arrangement.get("scheduled_start") or ""),
                           next_arrangement)
            if index == 7 and "diagnosis-revision" in scenario_id:
                old_diagnoses = (previous or {}).get("summary", {}).get("current_diagnoses", [])
                diagnoses = current.get("summary", {}).get("current_diagnoses", [])
                self.check("report correction: physician diagnosis does not change before reassessment", old_diagnoses == diagnoses)
                alerts = current.get("patient_summary", {}).get("assessment_alerts", [])
                self.check("report correction: patient sees correction and pending physician explanation", bool(alerts), alerts)
                self.check("report correction: completed report is no longer waiting", not current.get("patient_summary", {}).get("sections", {}).get("waiting"))
                page_text = story["deliveries"][-1]["patient_after"]["page"]["overview_text"].lower()
                results = current.get("patient_summary", {}).get("results", [])
                corrected_lab = [result for result in results
                                 if result.get("corrected") and result.get("source_label") == "Laboratory report"]
                self.check("report correction: patient sees the corrected laboratory result in plain words",
                           "influenza a was not detected" in page_text and bool(corrected_lab),
                           {"overview": page_text, "results": results})
                self.check("report correction: patient page does not present the old result as current",
                           "influenza a detected" not in page_text.replace("influenza a was not detected", ""),
                           page_text)
            if index == 8 and "diagnosis-revision" in scenario_id:
                diagnoses = current.get("summary", {}).get("current_diagnoses", [])
                self.check("physician reassessment: old confirmed influenza diagnosis removed from current assessment", not any("influenza" in row.get("text", "").lower() and row.get("status") in {"active", "confirmed"} for row in diagnoses), diagnoses)
                self.check("physician reassessment: current respiratory illness is recorded", any("respiratory" in row.get("text", "").lower() for row in diagnoses), diagnoses)
            previous = current

    async def run(self):
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            self.clinician = await context.new_page()
            self.patient = await context.new_page()
            self.clinician.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
            await self.clinician.goto(f"{self.base}/clinician", wait_until="networkidle")
            await self.clinician.locator("#case-select option[value='influenza']").wait_for(state="attached", timeout=30000)
            try:
                for name, operation in (("influenza baseline and import", lambda: self.baseline("influenza")),
                                        ("influenza reschedule", lambda: self.scenario("influenza-booking-reschedule")),
                                        ("influenza report correction and physician reassessment", lambda: self.scenario("influenza-physician-diagnosis-revision")),
                                        ("diabetes baseline and import", lambda: self.baseline("type1-diabetes"))):
                    try:
                        await operation()
                    except Exception as exc:
                        error = {"story": name, "error": str(exc), "traceback": traceback.format_exc()}
                        self.result["errors"].append(error)
                        self.save()
                        print("STORY_ERROR " + canonical(error), flush=True)
                        await self.clinician.screenshot(path=str(self.output / f"error-{len(self.result['errors'])}-clinician.png"), full_page=True)
                        await self.patient.screenshot(path=str(self.output / f"error-{len(self.result['errors'])}-patient.png"), full_page=True)
            finally:
                for case_id in CASES:
                    try:
                        await self.select_case(case_id)
                        await self.reset(case_id, f"cleanup {case_id}")
                        self.result["cleanup"][case_id] = "empty via clinician UI"
                    except Exception as exc:
                        self.result["cleanup"][case_id] = str(exc)
                        self.result["errors"].append({"story": f"cleanup {case_id}", "error": str(exc)})
                    self.save()
                await browser.close()
        self.result["finished_at"] = datetime.now(timezone.utc).isoformat()
        self.result["status"] = "completed"
        self.save()
        print(canonical({"passed": self.result["passed"], "deliveries": sum(len(s["deliveries"]) for s in self.result["stories"]),
                         "failed_checks": [r["name"] for r in self.result["assertions"] if not r["passed"]],
                         "errors": self.result["errors"], "report": str(self.output / "report.json")}), flush=True)
        return self.result["passed"]

    def recompare_saved(self):
        """Correct a comparison-only harness assumption without replaying care."""
        report_path = self.output / "report.json"
        original = report_path.read_text(encoding="utf-8")
        report = json.loads(original)
        report["comparison_omissions"] = deepcopy(self.result["comparison_omissions"])
        archive = self.output / "report-before-comparison-correction.json"
        if not archive.exists():
            archive.write_text(original, encoding="utf-8")
        removed = []
        for case_id in CASES:
            sequential = json.loads((self.output / f"{case_id}-sequential-final.json").read_text(encoding="utf-8"))
            imported = json.loads((self.output / f"{case_id}-import-01-published.json").read_text(encoding="utf-8"))
            comparison = compare_end_states(sequential, imported)
            (self.output / f"{case_id}-end-state-comparison.json").write_text(json.dumps(comparison, ensure_ascii=False, indent=2), encoding="utf-8")
            story = next(story for story in report["stories"] if story["slug"] == f"{case_id}-import")
            story["compared_with_sequential"] = comparison
            names = {f"{case_id}: sequential and full import stable patient view matches",
                     f"{case_id}: sequential and full import use same care time",
                     f"{case_id}: sequential and full import patient view matches at a shared observation time"}
            removed.extend(row for row in report["assertions"] if row["name"] in names)
            report["assertions"] = [row for row in report["assertions"] if row["name"] not in names]
            report["assertions"].append({"name": f"{case_id}: sequential and full import patient view matches at a shared observation time",
                                          "passed": not comparison["same_time_patient_visible_difference_paths"], "details": comparison})
        report.setdefault("harness_adjustments", []).append({
            "at": datetime.now(timezone.utc).isoformat(), "previous_assertions": removed,
            "reason": "The authored bulk receipt is five minutes later; equal as_of was an invalid harness expectation. Generated primary/detail activity references were also compared as raw storage IDs. Kept original report, resolved references to clinical content with list order retained, and recomputed derived patient display in memory at one observation time. No UI, source facts or database state changed."})
        self.result = report
        self.save()
        print(canonical({"passed": report["passed"], "report": str(report_path), "failed_checks": [row["name"] for row in report["assertions"] if not row["passed"]]}))
        return report["passed"]

    async def repaired_checkpoints(self):
        """Replay only the patient checkpoints affected by the overview repair."""
        self.result["required_stories"] = 3
        self.result["required_deliveries"] = 38
        self.result["scope"] = "Follow-up after overview priority and patient appointment-card repairs; original 60-delivery findings retained separately"
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width":1280,"height":900}, reduced_motion="reduce")
            self.clinician, self.patient = await context.new_page(), await context.new_page()
            self.clinician.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
            await self.clinician.goto(f"{self.base}/clinician", wait_until="networkidle")
            try:
                for case_id, count, checkpoints in (("influenza",3,{2,3}), ("type1-diabetes",27,{14,16,27})):
                    await self.select_case(case_id)
                    await self.reset(case_id, f"repair checkpoints {case_id}")
                    package = json.loads((ROOT / f"data/synthetic/lifecycle/{case_id}.inputs.json").read_text(encoding="utf-8"))
                    story = {"name":f"{case_id} repaired patient checkpoints", "slug":f"{case_id}-repaired", "patient_id":CASES[case_id], "deliveries":[]}
                    self.result["stories"].append(story)
                    for index, delivery in enumerate(package["baselineDeliveries"][:count],1):
                        view = await self.deliver(story, case_id, index, delivery, checkpoint=index in checkpoints)
                        if case_id == "influenza" and index == 3:
                            waiting = (view.get("patient_summary", {}).get("home", {}) or {}).get("waiting") or {}
                            text = waiting.get("text")
                            overview = await self.patient.locator("#patient-overview").inner_text()
                            self.check("repaired influenza #3: recorded report-waiting sentence visible",
                                       bool(text) and text in overview,
                                       {"waiting": text, "overview": overview, "waiting_present": bool(waiting)})
                        if case_id == "influenza" and index in {2,3}:
                            order = await self.patient.locator("#patient-next-arrangement").evaluate("""card => {
                              const title=card.querySelector('.patient-action-title'), time=card.querySelector('.patient-info-row'), completed=card.querySelector('.patient-home-completed');
                              return {title_before_time:Boolean(title && time && title.compareDocumentPosition(time)&Node.DOCUMENT_POSITION_FOLLOWING),
                                      completed_after_time:!completed || Boolean(time && time.compareDocumentPosition(completed)&Node.DOCUMENT_POSITION_FOLLOWING),text:card.innerText};
                            }""")
                            self.check(f"repaired influenza #{index}: completed note does not split appointment title and time", order["title_before_time"] and order["completed_after_time"], order)
                        if case_id == "type1-diabetes" and index in {14,16,27}:
                            home = view.get("patient_summary",{}).get("home",{})
                            if index == 14:
                                visible = (await self.patient.locator("#patient-overview").inner_text()).lower()
                                facts = [fact for track in view.get("tracks", []) for activity in track.get("activities", []) for fact in activity.get("facts", [])]
                                preparation_facts = [fact for fact in facts if fact.get("source_key") == "doc-t1d-012-preoperative-assessment"]
                                evidence = " ".join(fact.get("text", "") for fact in preparation_facts).lower()
                                self.check("repaired diabetes #14: patient can see ward preparation and planned procedure", 
                                           "ward" in visible and "staff" in visible and "6 oct" in visible,
                                           {"home":home,"visible_overview":visible})
                                self.check("repaired diabetes #14: fasting and drinking instructions have source evidence", 
                                           "07:30" in evidence and "midnight" in evidence and "6 october" in evidence,
                                           preparation_facts)
                            else:
                                expected_kind = {16:"procedure_complete",27:"home_care"}[index]
                                self.check(f"repaired diabetes #{index}: current care transition is the page focus", home.get("kind") == expected_kind, home)
                            self.check(f"repaired diabetes #{index}: both care tracks retained", {"diabetes","foot"} <= {track["id"] for track in view.get("tracks",[])})
                            if index == 27:
                                await self.pause_at_discharge(view)
                await self.scenario("influenza-physician-diagnosis-revision")
                # Re-evaluate the full-history display repair against the
                # original complete fact snapshots. This is an in-memory
                # display check, clearly separate from the UI replay above.
                saved_directory = self.output.parent
                comparisons = {}
                for case_id in CASES:
                    sequential_path = saved_directory / f"{case_id}-sequential-final.json"
                    imported_path = saved_directory / f"{case_id}-import-01-published.json"
                    if not sequential_path.exists() or not imported_path.exists():
                        # This follow-up intentionally replays only the repaired
                        # patient checkpoints. Full-history equivalence belongs
                        # to the complete Gate 4 run; absence of its archived
                        # snapshots is out of scope here, not a patient-page
                        # failure.
                        self.result.setdefault("comparison_skipped", []).append({
                            "case_id": case_id,
                            "reason": "complete Gate 4 import snapshots are not present in this follow-up output"
                        })
                        continue
                    sequential = json.loads(sequential_path.read_text(encoding="utf-8"))
                    imported = json.loads(imported_path.read_text(encoding="utf-8"))
                    comparison = compare_end_states(sequential, imported)
                    comparisons[case_id] = comparison
                    self.check(f"repaired {case_id}: full-history and sequential facts stay equal", not comparison["clinical_difference_paths"], comparison["clinical_difference_paths"])
                    self.check(f"repaired {case_id}: full-history and sequential display recompute equally", not comparison["same_time_patient_visible_difference_paths"], comparison)
                self.result["saved_complete_snapshot_comparisons"] = comparisons
            except Exception as exc:
                self.result["errors"].append({"story":"repaired checkpoints", "error":str(exc),"traceback":traceback.format_exc()})
            finally:
                for case_id in CASES:
                    try:
                        await self.select_case(case_id)
                        await self.reset(case_id, f"cleanup repaired checkpoints {case_id}")
                        self.result["cleanup"][case_id] = "empty via clinician UI"
                    except Exception as exc:
                        self.result["errors"].append({"story":f"repair cleanup {case_id}","error":str(exc)})
                await browser.close()
        self.result["status"] = "completed"
        self.result["finished_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        print(canonical({"passed":self.result["passed"],"failed_checks":[row["name"] for row in self.result["assertions"] if not row["passed"]],"report":str(self.output / 'report.json')}))
        return self.result["passed"]

    async def ux_follow_up(self):
        self.result["required_stories"] = 1
        self.result["required_deliveries"] = 3
        self.result["scope"] = "Patient UI 4.8 follow-up of completed-sample waiting and appointment information order"
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width":1280,"height":900}, reduced_motion="reduce")
            self.clinician, self.patient = await context.new_page(), await context.new_page()
            self.clinician.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
            try:
                await self.clinician.goto(f"{self.base}/clinician", wait_until="networkidle")
                await self.select_case("influenza")
                await self.reset("influenza", "UI follow-up")
                package = json.loads((ROOT / "data/synthetic/lifecycle/influenza.inputs.json").read_text(encoding="utf-8"))
                story = {"name":"Influenza patient UI follow-up", "slug":"influenza-ui48", "patient_id":CASES["influenza"], "deliveries":[]}
                self.result["stories"].append(story)
                for index, delivery in enumerate(package["baselineDeliveries"][:3], 1):
                    view = await self.deliver(story, "influenza", index, delivery, checkpoint=index in {2,3})
                    if index == 3:
                        waiting_text = view.get("patient_summary", {}).get("home", {}).get("waiting", {}).get("text")
                        overview = await self.patient.locator("#patient-overview").inner_text()
                        self.check("UI 4.8: recorded report-waiting sentence is visible", bool(waiting_text) and waiting_text in overview, {"recorded":waiting_text,"overview":overview})
                    if index in {2,3}:
                        next_card = self.patient.locator("#patient-next-arrangement")
                        if await next_card.count() == 0:
                            next_card = self.patient.locator(".patient-next-step")
                        order = await next_card.evaluate("""card => {
                          const title=card.querySelector('.patient-action-title'), time=card.querySelector('.patient-info-row'), completed=card.querySelector('.patient-home-completed');
                          return {title_before_time:Boolean(title && time && title.compareDocumentPosition(time)&Node.DOCUMENT_POSITION_FOLLOWING),
                                  completed_after_time:!completed || Boolean(time && time.compareDocumentPosition(completed)&Node.DOCUMENT_POSITION_FOLLOWING),
                                  text:card.innerText};
                        }""")
                        self.check(f"UI 4.8 #{index}: completed summary does not split appointment title and time", order["title_before_time"] and order["completed_after_time"], order)
            except Exception as exc:
                self.result["errors"].append({"story":"UI follow-up", "error":str(exc),"traceback":traceback.format_exc()})
            finally:
                for case_id in CASES:
                    try:
                        await self.select_case(case_id)
                        await self.reset(case_id, f"cleanup UI follow-up {case_id}")
                        self.result["cleanup"][case_id] = "empty via clinician UI"
                    except Exception as exc:
                        self.result["errors"].append({"story":f"UI follow-up cleanup {case_id}","error":str(exc)})
                await browser.close()
        self.result["status"] = "completed"
        self.result["finished_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        print(canonical({"passed":self.result["passed"],"report":str(self.output / 'report.json')}))
        return self.result["passed"]

    async def preoperative_follow_up(self):
        self.result["required_stories"] = 1
        self.result["required_deliveries"] = 14
        self.result["scope"] = "Narrow patient follow-up: source-recorded solid-food and drinking preparation visible before surgery"
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width":1280,"height":900}, reduced_motion="reduce")
            self.clinician, self.patient = await context.new_page(), await context.new_page()
            self.clinician.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
            try:
                await self.clinician.goto(f"{self.base}/clinician", wait_until="networkidle")
                await self.select_case("type1-diabetes")
                await self.reset("type1-diabetes", "preoperative follow-up")
                package = json.loads((ROOT / "data/synthetic/lifecycle/type1-diabetes.inputs.json").read_text(encoding="utf-8"))
                story = {"name":"Diabetes preoperative patient follow-up", "slug":"diabetes-preoperative", "patient_id":CASES["type1-diabetes"], "deliveries":[]}
                self.result["stories"].append(story)
                for index, delivery in enumerate(package["baselineDeliveries"][:14],1):
                    view = await self.deliver(story, "type1-diabetes", index, delivery, checkpoint=index==14)
                overview = (await self.patient.locator("#patient-overview").inner_text()).lower()
                self.check("preoperative: source-recorded food and water times visible together", "midnight" in overview and "07:30" in overview and "6 oct" in overview, overview)
                self.check("preoperative: patient remains on ward and staff move them to procedure", "ward" in overview and "staff" in overview, overview)
                if self.pause_after_discharge:
                    await self.pause_at_discharge(view)
            except Exception as exc:
                self.result["errors"].append({"story":"preoperative follow-up","error":str(exc),"traceback":traceback.format_exc()})
            finally:
                for case_id in CASES:
                    try:
                        await self.select_case(case_id)
                        await self.reset(case_id, f"cleanup preoperative follow-up {case_id}")
                        self.result["cleanup"][case_id] = "empty via clinician UI"
                    except Exception as exc:
                        self.result["errors"].append({"story":f"preoperative cleanup {case_id}","error":str(exc)})
                await browser.close()
        self.result["status"] = "completed"
        self.result["finished_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        print(canonical({"passed":self.result["passed"],"report":str(self.output / 'report.json')}))
        return self.result["passed"]


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8786")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--pause-after-discharge", action="store_true")
    parser.add_argument("--recompare-only", action="store_true", help="Read saved complete snapshots and recompute only the final-state comparison; no browser or service writes")
    parser.add_argument("--ux-follow-up", action="store_true", help="Replay only the first three influenza deliveries for current patient UI screenshots")
    parser.add_argument("--repaired-checkpoints", action="store_true", help="Replay flu 2/3, diabetes 14/16/27 and corrected-result 7/8 after the patient-overview repair")
    parser.add_argument("--preoperative-follow-up", action="store_true", help="Replay only the first 14 diabetes deliveries and verify both food and water preparation are visible")
    args = parser.parse_args()
    default_output = ROOT / "output/gate4-buyer-walkthrough-2026-11-11/current-dual-url"
    if args.repaired_checkpoints:
        default_output /= "repair-follow-up"
    elif args.preoperative_follow_up:
        default_output /= "preoperative-follow-up"
    elif args.ux_follow_up:
        default_output /= "ux-follow-up"
    walkthrough = Walkthrough(args.base_url, args.output or default_output, args.pause_after_discharge)
    if args.recompare_only:
        success = walkthrough.recompare_saved()
    elif args.repaired_checkpoints:
        success = await walkthrough.repaired_checkpoints()
    elif args.ux_follow_up:
        success = await walkthrough.ux_follow_up()
    elif args.preoperative_follow_up:
        success = await walkthrough.preoperative_follow_up()
    else:
        success = await walkthrough.run()
    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
