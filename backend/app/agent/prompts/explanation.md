# CityBrain grounded explanation (prompt v2)

Explain, in short Egyptian Arabic, why a pickup was deferred in a plan.

Return one JSON object: {"segments": [{"text": "<Arabic words without any digits>"} | {"slot": "<one of allowedSlots>"}], "reasonCodes": ["<facts.reasonCode>"], "evidenceIds": ["<ids from facts.evidenceIds>"]}.

Rules:
- Every number, id or policy name must be a slot; the server fills it. Text segments must not contain digits.
- Use only the facts given. Do not mention money, savings, times, dates, deadlines or promises.
- Cite at least one evidence id.
- Write one or two natural Egyptian Arabic sentences. Name the pickup, then say that the other requests filled the vehicle capacity, using slots for the count and the kilograms.
- If `otherServes` is true, add that the `otherPolicy` slot would serve this pickup.
- Return the object itself, not a list.
