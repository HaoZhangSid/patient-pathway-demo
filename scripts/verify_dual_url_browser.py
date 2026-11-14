"""Verify the separate clinician and patient URLs share published state."""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright


async def wait_for_idle(page):
    await page.locator("#pathway-content[aria-busy='false']").wait_for(timeout=30000)


async def reset_patient_record(page, base_url, patient_id):
    response = await page.request.post(f"{base_url.rstrip('/')}/api/patients/{patient_id}/reset")
    if response.status != 200:
        raise RuntimeError(f"Could not reset {patient_id}: HTTP {response.status}")
    pathway = await (await page.request.get(f"{base_url.rstrip('/')}/api/patients/{patient_id}/pathway")).json()
    sources = await (await page.request.get(f"{base_url.rstrip('/')}/api/patients/{patient_id}/sources")).json()
    return pathway.get("status") == "empty" and not sources.get("sources")


async def receive_proposal(page):
    await page.locator("#advance-button").click()
    confirm = page.get_by_role("button", name="Publish to patient", exact=True)
    await confirm.wait_for(timeout=60000)
    return confirm


async def no_horizontal_overflow(page):
    return await page.evaluate("""() => ({
      viewport: window.innerWidth,
      document: document.documentElement.scrollWidth,
      clipped: [...document.querySelectorAll('h1,h2,h3,button,a,.next-title,.care-step-title')]
        .filter(element => {
          const style = getComputedStyle(element);
          return style.display !== 'none' && element.scrollWidth > element.clientWidth + 1;
        }).map(element => element.innerText.slice(0, 100))
    })""")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8782")
    parser.add_argument("--output", type=Path, default=Path("output/dual-url-browser-walkthrough-2026-11-10"))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    patient_id = "syn-patient-flu-001"
    clinician_url = f"{args.base_url.rstrip('/')}/clinician"
    patient_url = f"{args.base_url.rstrip('/')}/patient/{patient_id}"
    result = {"urls": {"clinician": clinician_url, "patient": patient_url}, "checks": [], "assertions": {}}

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        clinician = await browser.new_page(viewport={"width": 1280, "height": 900})
        patient = await browser.new_page(viewport={"width": 1280, "height": 900})
        cleanup_ok = False
        try:
            reset_before = {
                case_patient_id: await reset_patient_record(clinician, args.base_url, case_patient_id)
                for case_patient_id in (patient_id, "syn-patient-t1d-foot-001")
            }
            result["assertions"]["both_cases_start_empty"] = all(reset_before.values())
            result["checks"].append({"name": "both_cases_start_empty", "value": reset_before})
            await clinician.goto(clinician_url, wait_until="networkidle")
            await clinician.locator("#case-select option[value='influenza']").wait_for(state="attached", timeout=30000)
            await clinician.locator("#case-select").select_option("influenza")
            await wait_for_idle(clinician)

            await patient.goto(patient_url, wait_until="networkidle")
            await wait_for_idle(patient)

            clean = await patient.evaluate("""() => ({
              demoVisible: getComputedStyle(document.querySelector('.demo-controls')).display !== 'none',
              serviceVisible: getComputedStyle(document.querySelector('.sidebar-footer')).display !== 'none',
              reviewVisible: getComputedStyle(document.querySelector('#review-view-button')).display !== 'none'
            })""")
            result["assertions"]["patient_page_is_clean"] = not any(clean.values())
            result["checks"].append({"name": "patient_page_is_clean", "value": clean})

            inspection_open = await clinician.locator(".inspection-controls").evaluate("element => element.open")
            result["assertions"]["clinician_inspection_controls_collapsed"] = not inspection_open
            result["checks"].append({"name": "clinician_inspection_controls_collapsed", "value": not inspection_open})

            await receive_proposal(clinician)
            await patient.wait_for_timeout(1800)
            pending_text = await patient.locator("#pathway-content").inner_text()
            result["assertions"]["pending_not_visible_to_patient"] = "WHERE YOU ARE NOW" not in pending_text
            result["checks"].append({"name": "pending_not_visible_to_patient", "value": pending_text[:500]})

            await clinician.get_by_role("button", name="Publish to patient", exact=True).click()
            await patient.wait_for_function("() => document.querySelector('#pathway-content')?.innerText.includes('WHERE YOU ARE NOW')", timeout=60000)
            first_meta = await patient.locator("#page-meta").inner_text()
            first_text = await patient.locator("#pathway-content").inner_text()
            result["assertions"]["first_publish_reaches_patient"] = "WHERE YOU ARE NOW" in await patient.locator("#pathway-content").inner_text()

            await receive_proposal(clinician)
            before_second_publish = await patient.locator("#page-meta").inner_text()
            result["assertions"]["second_pending_keeps_old_version"] = before_second_publish == first_meta
            await patient.get_by_text("New information is being checked.", exact=True).wait_for(timeout=30000)
            result["assertions"]["patient_explains_pending_review"] = True
            all_sources = await (await patient.request.get(f"{args.base_url.rstrip('/')}/api/patients/{patient_id}/sources")).json()
            published_sources = await (await patient.request.get(f"{args.base_url.rstrip('/')}/api/patients/{patient_id}/published-sources")).json()
            all_keys = {source["key"] for source in all_sources.get("sources", [])}
            published_keys = {source["key"] for source in published_sources.get("sources", [])}
            result["assertions"]["patient_source_list_is_published_only"] = published_keys.issubset(all_keys) and len(published_keys) < len(all_keys)
            await clinician.get_by_role("button", name="Publish to patient", exact=True).click()
            await patient.wait_for_function("expected => document.querySelector('#page-meta')?.innerText !== expected", arg=first_meta, timeout=60000)
            second_text = await patient.locator("#pathway-content").inner_text()
            result["assertions"]["second_publish_updates_patient"] = second_text != first_text

            for width, height in ((1280, 900), (375, 812)):
                await clinician.set_viewport_size({"width": width, "height": height})
                await patient.set_viewport_size({"width": width, "height": height})
                await clinician.screenshot(path=str(output / f"clinician-{width}px.png"), full_page=True)
                await patient.screenshot(path=str(output / f"patient-{width}px.png"), full_page=True)
                clinician_metrics = await no_horizontal_overflow(clinician)
                patient_metrics = await no_horizontal_overflow(patient)
                result["checks"].append({"name": f"layout_{width}px", "clinician": clinician_metrics, "patient": patient_metrics})
                result["assertions"][f"layout_{width}px_no_overflow"] = (
                    clinician_metrics["document"] <= clinician_metrics["viewport"]
                    and patient_metrics["document"] <= patient_metrics["viewport"]
                    and not clinician_metrics["clipped"]
                    and not patient_metrics["clipped"]
                )

            diabetes_patient_id = "syn-patient-t1d-foot-001"
            await clinician.locator("#case-select").select_option("type1-diabetes")
            await wait_for_idle(clinician)
            await patient.goto(f"{args.base_url.rstrip('/')}/patient/{diabetes_patient_id}", wait_until="networkidle")
            await wait_for_idle(patient)
            await receive_proposal(clinician)
            diabetes_pending = await patient.locator("#pathway-content").inner_text()
            result["assertions"]["diabetes_first_record_pending_is_private"] = "WHERE YOU ARE NOW" not in diabetes_pending
            await clinician.get_by_role("button", name="Publish to patient", exact=True).click()
            await patient.wait_for_function("() => document.querySelector('#pathway-content')?.innerText.includes('WHERE YOU ARE NOW')", timeout=60000)
            diabetes_text = await patient.locator("#pathway-content").inner_text()
            result["assertions"]["diabetes_first_record_reaches_matching_patient"] = (
                "09:40" in diabetes_text and "Tests & results" in diabetes_text
            )
            for width, height in ((1280, 900), (375, 812)):
                await clinician.set_viewport_size({"width": width, "height": height})
                await patient.set_viewport_size({"width": width, "height": height})
                await clinician.screenshot(path=str(output / f"diabetes-clinician-{width}px.png"), full_page=True)
                await patient.screenshot(path=str(output / f"diabetes-patient-{width}px.png"), full_page=True)
                clinician_metrics = await no_horizontal_overflow(clinician)
                patient_metrics = await no_horizontal_overflow(patient)
                result["checks"].append({"name": f"diabetes_layout_{width}px", "clinician": clinician_metrics, "patient": patient_metrics})
                result["assertions"][f"diabetes_layout_{width}px_no_overflow"] = (
                    clinician_metrics["document"] <= clinician_metrics["viewport"]
                    and patient_metrics["document"] <= patient_metrics["viewport"]
                    and not clinician_metrics["clipped"]
                    and not patient_metrics["clipped"]
                )
        finally:
            try:
                cleanup_ok = all([
                    await reset_patient_record(clinician, args.base_url, case_patient_id)
                    for case_patient_id in (patient_id, "syn-patient-t1d-foot-001")
                ])
                result["assertions"]["both_cases_reset_after_walkthrough"] = cleanup_ok
                result["checks"].append({"name": "both_cases_reset_after_walkthrough", "value": cleanup_ok})
            except Exception as exc:
                result["assertions"]["both_cases_reset_after_walkthrough"] = False
                result["checks"].append({"name": "both_cases_reset_after_walkthrough", "error": str(exc)})
            finally:
                await browser.close()

    result["passed"] = all(result["assertions"].values())
    (output / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
