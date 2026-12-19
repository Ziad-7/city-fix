# CityBrain demo runbook

Use a disposable local SQLite database. Never point these commands at a production database.

## 1. Backend

```bash
cd backend
uv sync --extra dev
LOCAL_SCHEMA_BOOTSTRAP=true SEED_ON_START=true uv run uvicorn app.main:app --port 8000   # first start creates + seeds
# second terminal:
uv run python -m scripts.seed_agent_demo        # four labelled synthetic pickups (80/45/35/20 kg)
```

Optional live model (keep the key out of Git): set `CITYBRAIN_AGENT_ENABLED=true`, `GEMINI_API_KEY`, and optionally `CITYBRAIN_AGENT_MODEL`. Without them every run is labelled `fallback` and `degraded` — say so on stage.

## 2. Frontends

```bash
cd apps/admin-web && npm ci && NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev      # :3001
cd apps/web && npm ci && NEXT_PUBLIC_API_MODE=api NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev   # :3000
```

Admin login `admin@cityfix.demo` / `FixCity2026!`. Citizen phone `01012345678`, OTP `123456`.

## 3. Walkthrough (about 6 minutes)

1. **Citizen** (web → report → "اكتب المشكلة بالعامية"): type `في ماسورة مكسورة قدام البيت والمياه مغرقة الشارع من امبارح`. FixFirst asks for the location. Answer with a street and drop a pin. Show the draft keeps "من امبارح" and marks severity as unconfirmed. Type `لا مش من امبارح، من يومين` and show the corrected draft. Point out nothing is filed until "تأكيد وإرسال".
2. **Overdue advisory** (Command Center → CityBrain → التنبيهات): press "فحص الآن" twice; one advisory per overdue work order, with its evidence.
3. **Collection plan** (CityBrain → خطة الجمع): district "مدينة نصر ثان (بيانات تجريبية)", depot prefilled, goal `خطط لجمع طلبات إعادة التدوير في مدينة نصر باستخدام عربيتين، حمولة كل عربية ١٠٠ كيلو`. Confirm interpreted fields. Show both policies serve 4 (no difference), the role timeline (CityBrain → CityOps → CityCycle) and the provenance badge.
4. **What-if**: "لو عربية واحدة" → frozen comparison: oldest-first 2 households / 100 kg, smallest-first 3 / 100 kg but defers RCY-DEMO-01.
5. **Replan for review**: type `عربية عطلت، خلّيها واحدة بنفس الحمولة`, confirm, show revision 2 and the comparison table. Press "ليه الطلب ده اتأجل؟" on RCY-DEMO-01.
6. **Approve** the chosen policy. Show the label "اعتماد الخطة لا يحرك عربيات" and that pickups are unchanged.

## 4. Checks before going on stage

```bash
cd backend && uv run --extra dev python -m pytest -q tests/test_agent_collection.py tests/test_agent_roles.py tests/test_agent_features.py tests/test_agent_citizen.py
uv run python -m ai_eval.agent.run_comparison --skip-scale   # writes ai_eval/agent/results/<run>.json
```

Rehearse once on a second machine. Keep an offline backup: a screen recording of steps 1–6 with the "بيانات تجريبية" label visible, stored outside the repository.
