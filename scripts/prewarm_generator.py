"""Run actual source extraction once; reuse the same versioned cache in evaluations."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor
from pathway_generator.store import Store


async def main():
    settings = replace(Settings.load(), max_concurrency=6)
    store = Store(settings.database)
    extractor = Extractor(settings, store)
    report = []
    async def one(case, source):
        try:
            result, usage = await extractor.extract(source, case.patient_id)
            row = {"case": case.id, "key": source.key, "facts": len(result.facts), "usage": usage, "status": "completed"}
            print(json.dumps({"case": case.id,"key": source.key,"facts":len(result.facts),"mode":usage.get("mode"),"cached":usage.get("cache_hit")}), flush=True)
        except Exception as exc:
            row = {"case":case.id,"key":source.key,"status":"failed","error":settings.redact(str(exc))}
            print(json.dumps(row), flush=True)
        report.append(row)
    try:
        await asyncio.gather(*(one(c,s) for c in load_cases().values() for s in c.records.values() if s.operation != "retract"))
        folder = Path("output/generator-live");folder.mkdir(parents=True,exist_ok=True)
        (folder/"extraction-run.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    finally:
        await extractor.close();store.close()
    print(json.dumps({"sources":len(report),"failed":sum(r['status']=='failed' for r in report)}),flush=True)

if __name__ == "__main__": asyncio.run(main())
