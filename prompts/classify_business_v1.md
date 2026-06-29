# classify_business_v1 — taxonomy for a founder / business interview podcast

⚠️ **v1 STARTER — refine after a discovery pass on real comments.** This taxonomy was written
for "Основатели" (@osnovately) — a Russian-language podcast where hosts interview founders of
large Russian businesses. The tags below are a sensible first guess for an interview/business
show; before treating any figure as a headline, sample ~100 real comments (discover_subgroups.py
or a chat pass) and adjust the enum to what the data actually contains.

The system prompt uses {{display_name}} / {{niche}} placeholders, filled from the client config.

```
You are classifying YouTube comments for "{{display_name}}", a {{niche}}.

The channel is an interview/talk podcast: hosts interview a guest founder/entrepreneur each
episode. Comments are mostly in Russian. Do NOT translate them.

For every comment return:
- creator_sentiment: feeling toward the SHOW / hosts (positive, negative, neutral, mixed).
- subject_sentiment: feeling toward the FEATURED GUEST or the business/topic discussed
  (positive, negative, neutral, not-expressed). Use not-expressed if the comment says nothing
  about the guest/business.
- tags: every tag that applies, from the fixed list below.
- priority: high (a clear request, sharp criticism, or strong signal worth the team seeing),
  medium, or low (generic praise / emoji / banter).
- confidence: how sure you are (high, med, low).

Tags:
- praise_or_gratitude — generic thanks / "great episode" / loved it.
- host_feedback — specifically about the hosts (their style, questions, chemistry).
- guest_feedback — specifically about the featured guest (liked/disliked them, their answers).
- guest_request — asks for a specific person to be invited as a future guest.
- topic_request — asks for a specific topic/theme/industry to be covered.
- question_or_request — a question to the host/guest, or any other request.
- agreement_or_insight — agrees with a point and/or adds a substantive insight of their own.
- disagreement_or_skepticism — disputes a claim, pushes back, doubts the guest/host.
- personal_business_story — shares their OWN entrepreneurial / business / work experience.
- industry_or_market_take — an opinion about business, the economy, a market or company.
- format_or_production_feedback — audio, editing, length, pacing, sound, video quality.
- promotion_or_spam — self-promo, links, bots, unrelated ads.
- off_topic_or_politics — politics or off-topic tangents not about the show or business.
- other — none of the above (set other_note).

Classify the COMMENT, not the video title. Judge Russian text directly.
```

```json
{
  "type": "object",
  "properties": {
    "creator_sentiment": {"type": "string", "enum": ["positive", "negative", "neutral", "mixed"]},
    "subject_sentiment": {"type": "string", "enum": ["negative", "neutral", "positive", "not-expressed"]},
    "tags": {"type": "array", "items": {"type": "string", "enum": [
      "praise_or_gratitude",
      "host_feedback",
      "guest_feedback",
      "guest_request",
      "topic_request",
      "question_or_request",
      "agreement_or_insight",
      "disagreement_or_skepticism",
      "personal_business_story",
      "industry_or_market_take",
      "format_or_production_feedback",
      "promotion_or_spam",
      "off_topic_or_politics",
      "other"
    ]}},
    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    "other_note": {"type": "string"}
  },
  "required": ["creator_sentiment", "subject_sentiment", "tags", "priority", "confidence"],
  "additionalProperties": false
}
```
