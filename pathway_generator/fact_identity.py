"""把准确来源事实绑定到稳定身份；生成与已批准证据恢复共用同一算法。"""
from hashlib import sha256
import json

from .models import BoundFact


# 不参与事实编号的派生／表达字段。离线评估工具也从这里取同一份清单，两边不会各算各的。
IDENTITY_EXCLUDED_FIELDS = frozenset({
    "care_track_title", "concept_keys", "patient_title", "patient_text",
    "episode_id", "responsible_party", "responsibility_text", "patient_use",
    "instruction_scope", "scope_transition", "report_events", "report_events_verified",
})


def bind_source_facts(extraction, source, received_at, reviews=None):
    """reviews：第二个模型对每条事实的复核结果（与 extraction.facts 同序），记在绑定后的事实上供题库统计。"""
    values = []
    reviews = list(reviews or [])
    for index, fact in enumerate(extraction.facts):
        clinical_identity = fact.model_dump(exclude=set(IDENTITY_EXCLUDED_FIELDS))
        token = json.dumps([source.identity.token(), source.revisionId, index, clinical_identity],
                           ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        values.append(BoundFact(**fact.model_dump(), fact_id="fact-" + sha256(token.encode()).hexdigest()[:20],
            source_key=source.key, source_revision=source.revisionId, source_identity=source.identity.token(),
            organization_id=source.organizationId, author_role=source.authorRole,
            authored_at=source.authoredAt, clinical_time=source.clinicalTime,
            received_at=received_at, encounter_id=source.sourcePayload.get("encounterId"), source_links=source.links,
            judgment_review=reviews[index] if index < len(reviews) else None))
    return values
