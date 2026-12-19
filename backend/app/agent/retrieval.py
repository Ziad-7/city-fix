"""Municipal knowledge answers: hybrid retrieval over a small reviewed collection, with citations.

Keyword (BM25) and embedding rankings are fused. Without a relevant passage the assistant says it has no
source. Generated sentences must cite a retrieved passage, may only use numbers that passage contains and
must share its wording; otherwise the passage itself is shown.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from app.agent.arabic import normalize
from app.agent.provider import ProviderFailure
from app.ai.keywords import detect_emergency
from app.config import settings
from app.models import Category, Department

FOLDER = Path(__file__).with_name("knowledge")
EMBED_MODEL = "gemini-embedding-001"
EMBED_DIMS = 256
TOP_K = 4
MIN_LEXICAL = 2.6
MIN_COSINE = 0.70
NO_SOURCE_AR = "معنديش مصدر متراجع بيجاوب على السؤال ده. اسأل موظف الحي أو الخط الساخن للجهة المختصة."
EMERGENCY_AR = "لو في خطر مباشر على حد، ابعد عن المكان واتصل بالطوارئ فورا: الإسعاف 123، النجدة 122، المطافي 180."
PROMISE = re.compile(r"(?:نضمن|مضمون|اكيد|هيتحل|هنحل|هيتصلح|هنصلح)")
STOP = set(
    "في من علي الي عن هل ايه اي ازاي امتي فين ليه مين كام انا انت احنا هو هي ده دي دول اللي لو ولا او ان بس كل "
    "عشان لما اعمل عايز عاوز ممكن اقدر تقدر بيتم يتم يعني كان لسه مش مفيش فيه بعد قبل مع لا ما هذا هذه التي الذي".split()
)
SYNONYMS = {
    "قمامه": "زباله",
    "مخلف": "زباله",
    "نفاي": "زباله",
    "كهربا": "كهرباء",
    "ازايز": "زجاج",
    "ازاز": "زجاج",
    "كراتين": "كرتون",
    "ورق": "كرتون",
    "كانز": "معادن",
    "شكوي": "شكاوي",
    "ابلغ": "بلاغ",
    "بلغ": "بلاغ",
    "اولع": "حرق",
    "نمره": "رقم",
    "نمر": "رقم",
    "ارقام": "رقم",
    "مجهول": "اسم",
    "اسمي": "اسم",
    "اسمك": "اسم",
    "موبايل": "الكتروني",
}


def tokens(text: str) -> list[str]:
    """Light stemming: enough to match "الزبالة" with "زبالة" without a morphology library."""
    out = []
    for raw in re.findall(r"[ء-ي]+|[a-z]+|\d+", normalize(text)):
        if raw in STOP:
            continue
        word = raw
        for prefix in ("وال", "بال", "فال", "كال", "لل", "ال", "و", "ب", "ل"):
            if word.startswith(prefix) and len(word) - len(prefix) >= 3:
                word = word[len(prefix) :]
                break
        word = SYNONYMS.get(word, word)
        for suffix in ("ات", "ين", "ها", "هم"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[: -len(suffix)]
                break
        word = SYNONYMS.get(word, word)
        if word not in STOP and len(word) > 1:
            out.append(word)
    return out


@lru_cache(maxsize=1)
def collection() -> dict:
    return json.loads((FOLDER / "municipal.json").read_text(encoding="utf-8"))


def passage_hash(passage: dict) -> str:
    return hashlib.sha256(f"{passage['titleAr']}\n{passage['textAr']}".encode()).hexdigest()[:16]


@lru_cache(maxsize=1)
def stored_vectors() -> dict[str, list[float]]:
    """Vectors from scripts/build_knowledge_index.py, keyed by text hash so an edited passage never uses a stale one."""
    path = FOLDER / "municipal.embeddings.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["vectors"] if data.get("model") == EMBED_MODEL and data.get("dims") == EMBED_DIMS else {}


def category_passages(db: Session) -> list[dict]:
    """Targets and hotlines are read live, so answers follow changes made by staff."""
    depts = {d.id: d for d in db.query(Department).all()}
    out = []
    for c in db.query(Category).order_by(Category.id).all():
        if c.id == "other":
            continue
        dept = depts.get(c.department_id)
        hotline = f" الخط الساخن للجهة {dept.external_hotline}." if dept and dept.external_hotline else ""
        out.append(
            {
                "id": f"KB-CAT-{c.id}",
                "audience": "all",
                "kind": "app_rule",
                "titleAr": f"بلاغ {c.label_ar}: الجهة المختصة والمدة المستهدفة",
                "textAr": f"بلاغ {c.label_ar} بيروح لجهة {dept.name_ar if dept else 'مرافق الحي'}. المدة المستهدفة للحل "
                f"{c.target_days} يوم من تاريخ البلاغ، وده هدف مش وعد.{hotline}",
                "source": "قاعدة بيانات سيتي فيكس: أنواع البلاغات",
            }
        )
    return out


def passages_for(db: Session, audience: str) -> list[dict]:
    allowed = {"all", "staff"} if audience == "staff" else {"all"}
    return [p for p in [*collection()["passages"], *category_passages(db)] if p["audience"] in allowed]


def lexical_scores(question: str, passages: list[dict]) -> dict[str, float]:
    """BM25 with the title counted twice."""
    docs = {p["id"]: tokens(f"{p['titleAr']} {p['titleAr']} {p['textAr']}") for p in passages}
    average = sum(map(len, docs.values())) / max(1, len(docs))
    scores: dict[str, float] = {}
    for term in set(tokens(question)):
        having = [pid for pid, words in docs.items() if term in words]
        if not having:
            continue
        idf = math.log(1 + (len(docs) - len(having) + 0.5) / (len(having) + 0.5))
        for pid in having:
            tf = docs[pid].count(term)
            scores[pid] = scores.get(pid, 0) + idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(docs[pid]) / average))
    return scores


def _unit(vector: list[float]) -> list[float]:
    size = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / size for x in vector]


async def embed(texts: list[str], task: str, timeout_s: float = 3.0, transport=None) -> list[list[float]] | None:
    """Gemini embeddings, or None when not configured or the call fails (keyword search still works)."""
    key = settings.gemini_api_key.strip()
    if not key or not settings.citybrain_agent_enabled:
        return None
    body = {
        "requests": [
            {
                "model": f"models/{EMBED_MODEL}",
                "content": {"parts": [{"text": t}]},
                "taskType": task,
                "outputDimensionality": EMBED_DIMS,
            }
            for t in texts
        ]
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{EMBED_MODEL}:batchEmbedContents"
    try:
        async with httpx.AsyncClient(timeout=timeout_s, transport=transport) as client:
            response = await client.post(url, headers={"x-goog-api-key": key}, json=body)
            response.raise_for_status()
            return [_unit(e["values"]) for e in response.json()["embeddings"]]
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None


async def retrieve(db: Session, question: str, audience: str) -> dict:
    passages = passages_for(db, audience)
    by_id = {p["id"]: p for p in passages}
    lexical = lexical_scores(question, passages)
    cosine: dict[str, float] = {}
    vectors = stored_vectors()
    query = await embed([question], "RETRIEVAL_QUERY") if vectors else None
    if query:
        for p in passages:
            stored = vectors.get(passage_hash(p))
            if stored:
                cosine[p["id"]] = sum(a * b for a, b in zip(query[0], stored, strict=True))
    eligible = {i for i, s in lexical.items() if s >= MIN_LEXICAL} | {i for i, s in cosine.items() if s >= MIN_COSINE}
    fused: dict[str, float] = {}
    for scores in (lexical, cosine):
        for rank, pid in enumerate(sorted(scores, key=lambda i: (-scores[i], i))):
            fused[pid] = fused.get(pid, 0) + 1 / (20 + rank)
    ranked = sorted(eligible, key=lambda i: (-fused[i], i))[:TOP_K]
    return {
        "mode": "hybrid" if cosine else "keyword",
        "passages": [by_id[i] for i in ranked],
        "scores": {i: {"lexical": round(lexical.get(i, 0), 2), "cosine": round(cosine.get(i, 0), 3)} for i in ranked},
    }


def check_answer(output: dict, passages: list[dict]) -> tuple[list[dict] | None, str | None]:
    """Every sentence needs a retrieved citation, numbers found in it, and wording that overlaps with it."""
    by_id = {p["id"]: p for p in passages}
    sentences = output.get("sentences")
    if not isinstance(sentences, list) or not 1 <= len(sentences) <= 4:
        return None, "sentence_count"
    out = []
    for s in sentences:
        text = s.get("textAr") if isinstance(s, dict) else None
        cited = s.get("citations") if isinstance(s, dict) else None
        if not isinstance(text, str) or not 3 <= len(text.strip()) <= 400:
            return None, "malformed_sentence"
        if not isinstance(cited, list) or not cited or any(c not in by_id for c in cited):
            return None, "bad_citation"
        support = normalize(" ".join(f"{by_id[c]['titleAr']} {by_id[c]['textAr']}" for c in cited))
        plain = normalize(text)
        if set(re.findall(r"\d+", plain)) - set(re.findall(r"\d+", support)):
            return None, "unsupported_number"
        if PROMISE.search(plain) and not PROMISE.search(support):
            return None, "promise"
        words = set(tokens(text))
        if words and len(words & set(tokens(support))) / len(words) < 0.5:
            return None, "weak_support"
        out.append({"textAr": text.strip(), "citations": list(dict.fromkeys(cited))})
    return out, None


def _public(passage: dict) -> dict:
    keys = ("id", "titleAr", "textAr", "kind", "source", "url", "checkedOn")
    return {k: passage[k] for k in keys if k in passage}


async def ask(db: Session, question: str, audience: str, provider) -> dict:
    """``source``: model (checked generated answer), passage (the source text itself) or none (no source found)."""
    found = await retrieve(db, question, audience)
    passages = found["passages"]
    base = {
        "question": question,
        "collectionVersion": collection()["version"],
        "noteAr": collection()["noteAr"],
        "retrieval": found["mode"],
        "emergencyAr": EMERGENCY_AR if detect_emergency(question) else None,
        "model": None,
        "fallbackReason": None,
    }
    nothing = {**base, "answered": False, "sentences": [], "textAr": NO_SOURCE_AR, "source": "none", "passages": []}
    if not passages:
        return nothing
    reason: str | None = "no_provider"
    if provider is not None:
        context = {
            "question": question[:500],
            "passages": [{"id": p["id"], "title": p["titleAr"], "text": p["textAr"]} for p in passages],
        }
        try:
            raw = await provider.complete_json("knowledge", "Answer from the passages only.", context, 7.0)
            if raw.get("answerable") is False:
                return nothing
            sentences, reason = check_answer(raw, passages)
            if sentences:
                cited = {c for s in sentences for c in s["citations"]}
                used = getattr(provider, "models_used", None) or [None]
                return {
                    **base,
                    "answered": True,
                    "sentences": sentences,
                    "textAr": " ".join(s["textAr"] for s in sentences),
                    "source": "model",
                    "model": used[-1],
                    "passages": [_public(p) for p in passages if p["id"] in cited],
                }
        except ProviderFailure as exc:
            reason = exc.code
    top = passages[0]
    return {
        **base,
        "answered": True,
        "sentences": [{"textAr": top["textAr"], "citations": [top["id"]]}],
        "textAr": top["textAr"],
        "source": "passage",
        "fallbackReason": reason,
        "passages": [_public(top)],
    }
