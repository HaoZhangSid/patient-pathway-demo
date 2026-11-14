"""Walk the patient UI through Gate 2 checkpoints at desktop and phone widths."""
import argparse
import asyncio
import json
from pathlib import Path
import re

from playwright.async_api import async_playwright
from evaluate_generator import semantic_signature


async def wait_for_review(page):
    await page.locator("#review-view-button .view-badge").wait_for(timeout=60000)


async def confirm_update(page):
    await wait_for_review(page)
    await page.locator("#review-view-button").click()
    confirm = page.get_by_role("button", name="Confirm and update patient pathway")
    await confirm.wait_for(timeout=10000)
    await confirm.click()
    await page.locator("#review-view-button .view-badge").wait_for(state="detached", timeout=60000)
    await page.locator("#pathway-content[aria-busy='false']").wait_for()


async def receive_and_confirm(page):
    await ensure_controls_open(page)
    await page.locator("#advance-button").click()
    await confirm_update(page)


async def screenshot_checkpoint(page, output, name, width, height):
    if await page.locator(".demo-controls").is_visible() and await page.locator(".demo-controls").evaluate("element => element.open"):
        await page.locator(".demo-controls > summary").click()
    if await page.locator("#notice").is_visible():
        await page.locator("#dismiss-notice").click()
    await page.set_viewport_size({"width": width, "height": height})
    await page.wait_for_timeout(150)
    metrics = await page.evaluate("""() => ({
      viewport: window.innerWidth,
      document: document.documentElement.scrollWidth,
      body: document.body.innerText,
      clipped: [...document.querySelectorAll('.stage-name, .stage-status, .stage-evidence, .next-title, .next-status, .next-time, .next-location, .activity-title, .activity-preview, .status, .track-tab, .care-step-title')]
        .filter(element => {
          const style = getComputedStyle(element);
          const box = element.getBoundingClientRect();
          return style.display !== 'none' && box.width > 0 && box.height > 0 && (element.scrollWidth > element.clientWidth + 1 || element.scrollHeight > element.clientHeight + 1);
        })
        .map(element => ({className: element.className, text: element.innerText.slice(0, 120)}))
      })""")
    patient_mode = await page.locator("#patient-view-button").get_attribute("aria-pressed") == "true"
    patient_chrome_clean = not patient_mode or (
        not await page.locator(".demo-controls, .sidebar-footer").evaluate_all("elements => elements.some(element => getComputedStyle(element).display !== 'none' && element.getBoundingClientRect().width > 0)")
        and not any(label in metrics["body"].casefold() for label in ("demo controls", "generator connected", "receive next update", "import complete record", "inspection controls"))
    )
    path = output / f"{name}-{width}px.png"
    await page.screenshot(path=str(path), full_page=True)
    return {
        "name": name,
        "width": width,
        "height": height,
        "horizontal_overflow": metrics["document"] > metrics["viewport"],
        "clipped_text": metrics["clipped"],
        "patient_chrome_clean": patient_chrome_clean,
        "visible_text": metrics["body"][:6000],
        "screenshot": str(path.resolve()),
    }


async def ensure_controls_open(page):
    if await page.locator("#patient-view-button").get_attribute("aria-pressed") == "true":
        await page.locator("#review-view-button").click()
        await page.locator(".demo-controls").wait_for(state="visible")
    if not await page.locator(".demo-controls").evaluate("element => element.open"):
        await page.locator(".demo-controls > summary").click()
    if await page.locator(".scenario-controls").count() and not await page.locator(".scenario-controls").evaluate("element => element.open"):
        await page.locator(".scenario-controls > summary").click()


async def select_case(page, case_id):
    await ensure_controls_open(page)
    await page.locator("#case-select").select_option(case_id)
    await page.locator("#pathway-content[aria-busy='false']").wait_for(timeout=15000)


async def patient_pathway(page, patient_id):
    origin = page.url.split("/clinician", 1)[0].rstrip("/")
    response = await page.request.get(f"{origin}/api/patients/{patient_id}/pathway")
    if response.status != 200:
        raise AssertionError(f"Could not read the published pathway for {patient_id}.")
    return await response.json()


async def reset_patient(page):
    button = page.locator("#reset-button")
    if not await button.is_enabled():
        raise AssertionError("The clinician reset control is unavailable.")
    await button.click()
    await page.locator("#notice[role='status']").wait_for(state="visible", timeout=15000)
    await page.locator("#notice-text").filter(has_text=re.compile(r"reset", re.I)).wait_for(timeout=15000)
    await page.locator(".empty-state h2").filter(has_text="Ready for the next record.").wait_for(timeout=15000)


async def reset_if_populated(page):
    if await page.locator("#reset-button").is_enabled():
        await reset_patient(page)


async def open_step(page, date_text):
    summary = page.locator(".care-step-summary", has_text=date_text).first
    await summary.wait_for(timeout=10000)
    group = summary.locator("..")
    if await group.get_attribute("open") is None:
        await summary.click()


async def open_activity(page, text):
    activity = page.locator(".activity-card", has_text=text).first
    await activity.wait_for(state="attached", timeout=10000)
    group = activity.locator("xpath=ancestor::details[contains(@class, 'care-step')]")
    if await group.get_attribute("open") is None:
        await group.locator(".care-step-summary").click()
    await activity.scroll_into_view_if_needed()
    return activity


async def select_track(page, title):
    tab = page.locator(".track-tab", has_text=title).first
    await tab.wait_for(timeout=10000)
    await tab.click()
    await page.locator(".track-tab", has_text=title).first.wait_for()
    if await tab.get_attribute("aria-selected") != "true":
        raise AssertionError(f"The {title} care track did not become selected.")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8772/")
    parser.add_argument("--output", type=Path, default=Path("output/gate2-browser-walkthrough-2026-11-10"))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    checkpoints = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
        await page.goto(args.base_url, wait_until="networkidle")
        await page.locator("#case-select option[value='influenza']").wait_for(state="attached", timeout=15000)
        await select_case(page, "influenza")
        await ensure_controls_open(page)
        await reset_if_populated(page)

        await receive_and_confirm(page)
        stage_source = page.get_by_role("button", name="Open a source record supporting this care stage")
        await stage_source.wait_for(timeout=10000)
        await stage_source.click()
        stage_dialog = page.locator("#detail-dialog")
        await stage_dialog.wait_for(state="visible")
        if not await stage_dialog.locator(".source-chip").count():
            raise AssertionError("The current care stage opened without a source record.")
        await page.locator("#close-drawer").click()
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-first-contact", 1280, 900))
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-first-contact", 375, 812))

        await page.set_viewport_size({"width": 1280, "height": 900})
        await receive_and_confirm(page)
        await receive_and_confirm(page)
        waiting_text = await page.locator("#pathway-content").inner_text()
        if "PCR" not in waiting_text and "result" not in waiting_text.lower():
            raise AssertionError("The influenza report-waiting state is not visible after the third delivery.")
        influenza_diagnosis_link = page.get_by_role("button", name="Open the source record and fixed explanation for this assessment")
        await influenza_diagnosis_link.click()
        influenza_dialog = page.locator("#detail-dialog")
        await influenza_dialog.wait_for(state="visible")
        if not await influenza_dialog.locator(".source-chip").count():
            raise AssertionError("The influenza assessment opened without a source link.")
        if not await influenza_dialog.locator(".knowledge-link").count():
            raise AssertionError("The influenza assessment opened without its fixed knowledge link.")
        await page.locator("#close-drawer").click()
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-report-waiting", 1280, 900))
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-report-waiting", 375, 812))

        await page.set_viewport_size({"width": 1280, "height": 900})
        await ensure_controls_open(page)
        await page.locator("#scenario-select").select_option("influenza-booking-reschedule")
        await page.locator("#scenario-button").click()
        await confirm_update(page)
        for _ in range(5):
            await receive_and_confirm(page)
        await ensure_controls_open(page)
        await page.locator("#advance-button").click()
        await wait_for_review(page)
        await page.locator("#patient-view-button").click()
        before_text = await page.locator("#pathway-content").inner_text()
        if "10 Feb" not in before_text:
            raise AssertionError("The confirmed patient view did not retain the old 10 February appointment before review.")
        if "11 Feb" in before_text:
            raise AssertionError("The new appointment appeared to the patient before clinician confirmation.")
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-reschedule-before-confirmation", 1280, 900))
        await confirm_update(page)
        after_text = await page.locator("#pathway-content").inner_text()
        for expected in ("11 Feb", "previous arrangement", "no longer current", "current arrangement"):
            if expected.casefold() not in after_text.casefold():
                raise AssertionError(f"After rescheduling, the patient page is missing: {expected}")
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-reschedule-confirmed", 1280, 900))
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-reschedule-confirmed", 375, 812))

        await ensure_controls_open(page)
        await page.locator("#scenario-select").select_option("influenza-physician-diagnosis-revision")
        await page.locator("#scenario-button").click()
        await confirm_update(page)
        for _ in range(5):
            await receive_and_confirm(page)
        pre_correction = await patient_pathway(page, "syn-patient-flu-001")
        pre_diagnoses = pre_correction.get("summary", {}).get("current_diagnoses", [])
        if not any("influenza" in diagnosis.get("text", "").casefold() for diagnosis in pre_diagnoses):
            raise AssertionError("The six-event baseline does not show the recorded influenza assessment before correction.")
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-before-result-correction", 1280, 900))

        await ensure_controls_open(page)
        await page.locator("#advance-button").click()
        await wait_for_review(page)
        while_correction_pending = await patient_pathway(page, "syn-patient-flu-001")
        if semantic_signature(pre_correction) != semantic_signature(while_correction_pending):
            raise AssertionError("The patient pathway changed before the corrected report was confirmed.")
        await page.locator("#patient-view-button").click()
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-correction-pending-patient", 1280, 900))
        await page.locator("#review-view-button").click()
        await page.locator("#pathway-content[aria-busy='false']").wait_for()
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-correction-pending-review", 1280, 900))
        await page.locator("#patient-view-button").click()
        await confirm_update(page)
        corrected_report = await patient_pathway(page, "syn-patient-flu-001")
        corrected_diagnoses = corrected_report.get("summary", {}).get("current_diagnoses", [])
        if not any("influenza" in diagnosis.get("text", "").casefold() and diagnosis.get("status") == "confirmed" for diagnosis in corrected_diagnoses):
            raise AssertionError("The PCR correction changed the physician's diagnosis before an explicit reassessment arrived.")
        patient_alerts = corrected_report.get("patient_summary", {}).get("assessment_alerts", [])
        if not patient_alerts or not any("influenza-report-result-corrected" in alert.get("source_keys", []) for alert in patient_alerts):
            raise AssertionError("The corrected report is not explained to the patient with a source link while the earlier assessment remains current.")
        if corrected_report.get("patient_summary", {}).get("sections", {}).get("waiting"):
            raise AssertionError("The patient still sees the PCR result as waiting after the corrected final report arrived.")
        alert_text = await page.locator("#pathway-content").inner_text()
        for expected in ("report was corrected", "team has been notified", "no newer clinician assessment"):
            if expected not in alert_text.casefold():
                raise AssertionError(f"The corrected-report note is missing patient wording: {expected}")
        alert_source = page.locator(".assessment-review-sources .source-chip").first
        await alert_source.click()
        correction_dialog = page.locator("#detail-dialog")
        await correction_dialog.wait_for(state="visible")
        correction_source_text = (await correction_dialog.inner_text()).casefold()
        if "correction" not in correction_source_text or "not detected" not in correction_source_text:
            raise AssertionError("The corrected-report patient alert did not open the corrected source record.")
        await page.locator("#close-drawer").click()
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-corrected-result-confirmed", 375, 812))
        corrected_activity = await open_activity(page, "Influenza A RNA was not detected")
        corrected_text = (await corrected_activity.inner_text()).casefold()
        if "not detected" not in corrected_text:
            raise AssertionError("The corrected PCR result is not visible after review confirmation.")
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-corrected-result-confirmed", 1280, 900))

        await receive_and_confirm(page)
        revised_diagnosis = await patient_pathway(page, "syn-patient-flu-001")
        current_diagnoses = revised_diagnosis.get("summary", {}).get("current_diagnoses", [])
        if revised_diagnosis.get("patient_summary", {}).get("assessment_alerts"):
            raise AssertionError("The corrected-report note remained after the physician documented an updated assessment.")
        if any("influenza" in diagnosis.get("text", "").casefold() and diagnosis.get("status") in {"confirmed", "active"} for diagnosis in current_diagnoses):
            raise AssertionError("The withdrawn influenza diagnosis is still presented as a current confirmed diagnosis.")
        if not any("respiratory" in diagnosis.get("text", "").casefold() for diagnosis in current_diagnoses):
            raise AssertionError("The explicit physician reassessment is missing from current diagnoses.")
        final_revision_text = (await page.locator("#pathway-content").inner_text()).casefold()
        if "not yet confirmed" not in final_revision_text and "cause unconfirmed" not in final_revision_text:
            raise AssertionError("The patient page does not explain that the illness cause remains unconfirmed.")
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-physician-reassessment", 1280, 900))
        checkpoints.append(await screenshot_checkpoint(page, output, "influenza-physician-reassessment", 375, 812))

        await select_case(page, "type1-diabetes")
        await ensure_controls_open(page)
        await reset_patient(page)
        await receive_and_confirm(page)
        first_diabetes = await page.locator("#pathway-content").inner_text()
        if "Tests & results" not in first_diabetes or "09:40" not in first_diabetes:
            raise AssertionError("The first diabetes update does not show the expected assessment and lab collection step.")
        checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-first-update", 1280, 900))
        checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-first-update", 375, 812))

        for delivery in range(2, 37):
            await receive_and_confirm(page)
            if delivery == 14:
                checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-preoperative-plan", 1280, 900))
            elif delivery == 16:
                await select_track(page, "Foot care")
                await open_step(page, "6 Oct 2025")
                surgery_text = (await page.locator("#pathway-content").inner_text()).casefold()
                if "debridement" not in surgery_text:
                    raise AssertionError("The sixteenth diabetes update does not show the recorded debridement.")
                checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-after-debridement", 1280, 900))
                checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-after-debridement", 375, 812))
            elif delivery == 27:
                await select_track(page, "Foot care")
                await open_step(page, "8 Oct 2025")
                discharge_text = (await page.locator("#pathway-content").inner_text()).casefold()
                if "discharge" not in discharge_text or "wound" not in discharge_text:
                    raise AssertionError("The twenty-seventh diabetes update does not show discharge and wound care.")
                checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-discharge-and-wound-care", 1280, 900))
            elif delivery == 36:
                checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-sequential-final", 1280, 900))
                checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-sequential-final", 375, 812))

        await ensure_controls_open(page)
        response = await page.request.get(f"{args.base_url.rstrip('/')}/api/patients/syn-patient-t1d-foot-001/pathway")
        if response.status != 200:
            raise AssertionError("Could not read the final sequential diabetes pathway.")
        sequential_end = await response.json()
        await reset_patient(page)
        await page.locator("#import-button").click()
        await confirm_update(page)
        response = await page.request.get(f"{args.base_url.rstrip('/')}/api/patients/syn-patient-t1d-foot-001/pathway")
        if response.status != 200:
            raise AssertionError("Could not read the complete-import diabetes pathway.")
        imported_end = await response.json()
        if semantic_signature(sequential_end) != semantic_signature(imported_end):
            raise AssertionError("Sequential receipt and full-history import did not reach the same patient-facing clinical state.")
        final_diabetes = await page.locator("#pathway-content").inner_text()
        if "Diabetes care" not in final_diabetes or "Foot care" not in final_diabetes:
            raise AssertionError("The final diabetes pathway does not show both the long-term and foot-care tracks.")
        diabetes_stage_source = page.get_by_role("button", name="Open a source record supporting this care stage")
        await diabetes_stage_source.wait_for(timeout=10000)
        await diabetes_stage_source.click()
        diabetes_stage_dialog = page.locator("#detail-dialog")
        await diabetes_stage_dialog.wait_for(state="visible")
        if not await diabetes_stage_dialog.locator(".source-chip").count():
            raise AssertionError("The diabetes current care stage opened without a source record.")
        await page.locator("#close-drawer").click()
        foot_summary = page.get_by_role("button", name="Open a source record supporting Foot care · Completed")
        await foot_summary.click()
        foot_summary_dialog = page.locator("#detail-dialog")
        await foot_summary_dialog.wait_for(state="visible")
        if not await foot_summary_dialog.locator(".source-chip").count():
            raise AssertionError("The completed foot-care summary opened without its supporting source record.")
        await page.locator("#close-drawer").click()
        checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-full-history", 1280, 900))
        checkpoints.append(await screenshot_checkpoint(page, output, "diabetes-full-history", 375, 812))

        diagnosis_link = page.get_by_role("button", name="Open the source record and fixed explanation for this assessment")
        await diagnosis_link.click()
        dialog = page.locator("#detail-dialog")
        await dialog.wait_for(state="visible")
        if not await dialog.locator(".source-chip").count():
            raise AssertionError("The current diagnosis opened without a source link.")
        if not await dialog.locator(".knowledge-link").count():
            raise AssertionError("The current diagnosis opened without its fixed knowledge link.")
        await page.locator("#close-drawer").click()

        await browser.close()
    result = {
        "base_url": args.base_url,
        "browser": "Playwright Chromium",
        "cases": ["influenza", "type1-diabetes"],
        "checkpoints": checkpoints,
        "assertions": {
            "influenza_report_waiting_after_third_delivery": True,
            "patient_view_stays_old_until_confirmation": True,
            "reschedule_shows_previous_and_current_time": True,
            "influenza_current_assessment_opens_source_and_knowledge": True,
            "corrected_report_waits_for_review": True,
            "corrected_report_does_not_silently_change_diagnosis": True,
            "explicit_physician_reassessment_updates_current_diagnosis": True,
            "current_diagnosis_opens_source_and_knowledge": True,
            "current_care_stage_opens_source": True,
            "completed_other_track_opens_source": True,
            "diabetes_long_term_and_foot_tracks_both_visible": True,
            "diabetes_all_36_updates_confirmed_sequentially": True,
            "diabetes_sequential_equals_full_import": True,
            "375px_no_horizontal_overflow": all(not row["horizontal_overflow"] for row in checkpoints if row["width"] == 375),
            "patient_view_hides_demo_chrome": all(row.get("patient_chrome_clean", True) for row in checkpoints),
        },
    }
    (output / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "checkpoints"}, ensure_ascii=False, indent=2))
    if not result["assertions"]["375px_no_horizontal_overflow"]:
        raise AssertionError("At least one mobile viewport has horizontal overflow.")
    if not result["assertions"]["patient_view_hides_demo_chrome"]:
        raise AssertionError("Developer playback or connection controls are visible in the patient view.")
    clipped = [item for row in checkpoints for item in row["clipped_text"]]
    if clipped:
        raise AssertionError(f"Visible patient text is clipped: {clipped[:5]}")


if __name__ == "__main__":
    asyncio.run(main())
