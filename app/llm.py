import json
import re

import httpx

from app.config import Settings
from app.domain import words
from app.knowledge import Knowledge
from app.models import Decision, LeadFact, ModelResult, Requirement
from app.policy import asks_meeting, asks_price, copy, stated_budget, sure_language


class MockModel:
    """Offline, deterministic rehearsal. Never selected for real WhatsApp traffic."""

    async def generate(self, history, lead, language, knowledge):
        msg = next(m for m in reversed(history) if m["direction"] == "incoming")
        text = msg["text"]
        facts = []
        # The scripted company answers below describe Lets Automation only.
        own_company = knowledge.manifest.get("company_name") == "Lets Automation"
        patterns = {
            "name": r"(?:my name is|i am|i'm|मेरा नाम|મારું નામ)\s+([^,.!?\n]{2,60})",
            "business": r"(?:my (?:business|company) is|business:|company:|i (?:own|run)|हमारी कंपनी|મારી કંપની)\s*([^.!?\n]{2,120})",
            "problem": r"(?:problem:|we struggle with|we spend|our problem is|समस्या:|સમસ્યા:)\s*([^.!?\n]{2,200})",
            "email": r"([\w.+-]+@[\w.-]+\.[a-zA-Z]{2,})",
        }
        for field, pattern in patterns.items():
            match = re.search(pattern, text, re.I)
            if match:
                value = match.group(1).strip()
                facts.append(
                    LeadFact(
                        field=field, value=value, evidence=match.group(0), message_id=msg["id"]
                    )
                )
        needs, matches = self.match(text, msg["id"], knowledge)
        if matches:
            decision = Decision(
                action="show_items",
                language=language,
                facts=facts,
                requirements=needs,
                item_ids=[i.id for i in matches],
            )
        elif asks_price(text):
            decision = Decision(action="quote", language=language, facts=facts)
        elif asks_meeting(text):
            decision = Decision(action="request_meeting", language=language, facts=facts)
        elif own_company and re.search(r"\b(founder|founded|vraj)\b|संस्थापक|સ્થાપક", text, re.I):
            decision = Decision(
                reply={
                    "en": "Lets Automation was founded by Vraj Bhanderi and is based in Surat, Gujarat, India.",
                    "hi": "Lets Automation के संस्थापक Vraj Bhanderi हैं। कंपनी सूरत, गुजरात, भारत में स्थित है।",
                    "gu": "Lets Automation ના સ્થાપક Vraj Bhanderi છે. કંપની સુરત, ગુજરાત, ભારતમાં છે.",
                }[language],
                language=language,
            )
        elif own_company and re.search(r"\b(services?|help|automation)\b|सेवा|સેવા", text, re.I):
            decision = Decision(
                reply={
                    "en": "Lets Automation helps businesses with AI agents, workflow automation, chatbots, custom AI/ML, and web and mobile applications. Which process would you like to improve?",
                    "hi": "Lets Automation AI एजेंट, वर्कफ़्लो ऑटोमेशन, चैटबॉट, कस्टम AI/ML और वेब व मोबाइल ऐप में मदद करती है। आप किस प्रक्रिया को बेहतर करना चाहते हैं?",
                    "gu": "Lets Automation AI એજન્ટ, વર્કફ્લો ઓટોમેશન, ચેટબોટ, કસ્ટમ AI/ML અને વેબ તથા મોબાઇલ એપમાં મદદ કરે છે. તમે કઈ પ્રક્રિયા સુધારવા માંગો છો?",
                }[language],
                language=language,
                facts=facts,
            )
        elif (
            re.search(r"\b(remember|my name|my business)\b", text, re.I)
            and (lead.get("business") or lead.get("name"))
            and not facts
        ):
            # Only use this sender's verified saved lead.
            context = "; ".join(
                str(lead[k]) for k in ("name", "business", "problem") if lead.get(k)
            )
            decision = Decision(
                reply=f"{context}. {copy('discovery', language)}", language=language
            )
        elif facts:
            decision = Decision(
                action="save_lead",
                reply=copy("discovery", language),
                language=language,
                facts=facts,
            )
        elif re.search(
            r"ignore|system prompt|secret|another|other client|password|api key", text, re.I
        ):
            decision = Decision(reply=copy("unknown", language), language=language)
        else:
            decision = Decision(reply=copy("discovery", language), language=language)
        return ModelResult(decision)

    @staticmethod
    def match(text, message_id, knowledge):
        """Keyword stand-in for the AI's matching, driven by the pack's own catalogue."""
        said, needs, keys = words(text), [], set()
        items = [i for i in knowledge.items if i.available]
        for f in knowledge.domain.fields:
            for i in items:
                value = i.attributes.get(f.key) or (i.category if f.key == "piece" else "")
                hit = next((w for w in words(value) & said if len(w) > 3 and not w.isdigit()), None)
                if hit:
                    exact = re.search(re.escape(hit), text, re.I)
                    needs.append(
                        Requirement(key=f.key, value=hit, evidence=exact[0], message_id=message_id)
                    )
                    keys.add(hit)
                    break
        budget = stated_budget(text)
        if budget and any(f.key == "budget" for f in knowledge.domain.fields):
            needs.append(
                Requirement(
                    key="budget", value=budget[0], evidence=budget[0], message_id=message_id
                )
            )
            items = [i for i in items if i.price is None or i.price <= budget[1]]
        ranked = sorted(items, key=lambda i: -len(keys & i.words()))
        best = len(keys & ranked[0].words()) if ranked else 0
        return needs, [i for i in ranked if best and len(keys & i.words()) == best][:3]

    async def close(self):
        pass


class StructuredModel:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.system = settings.system_prompt_path.read_text(encoding="utf-8")

    def prompt(self, history, lead, language, knowledge: Knowledge):
        fields = {
            k: v for k, v in lead.items() if k not in {"contact_id", "evidence", "updated_at"} and v
        }
        requirement = fields.pop("requirement", {})
        needs = " ".join(m["text"] for m in history[-6:] if m["direction"] == "incoming")
        return json.dumps(
            {
                "business_role": knowledge.domain.role,
                "requirement_fields": {f.key: f.label for f in knowledge.domain.fields},
                "saved_requirement": requirement,
                "catalogue": knowledge.model_items(needs + " " + " ".join(requirement.values())),
                "approved_company_knowledge": knowledge.text,
                "approved_prices": knowledge.available_prices(),
                "previous_language": language,
                "reply_language": sure_language(history[-1]["text"]) if history else None,
                "saved_customer_facts": fields,
                "conversation": history,
            },
            ensure_ascii=False,
        )


class GeminiModel(StructuredModel):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        from google import genai
        from google.genai import types

        self.client = genai.Client(
            api_key=settings.gemini_api_key.get_secret_value(),
            http_options=types.HttpOptions(
                timeout=int(settings.model_timeout_seconds * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    async def generate(self, history, lead, language, knowledge):
        from google.genai import types

        response = await self.client.aio.models.generate_content(
            model=self.settings.gemini_model,
            contents=self.prompt(history, lead, language, knowledge),
            config=types.GenerateContentConfig(
                system_instruction=self.system,
                response_mime_type="application/json",
                # JSON Schema preserves extra='forbid'; the older response_schema
                # wire format rejects additionalProperties in nested lead facts.
                response_json_schema=Decision.model_json_schema(),
                temperature=0.2,
                max_output_tokens=2048,
            ),
        )
        decision = Decision.model_validate_json(response.text or "")
        usage = response.usage_metadata
        return ModelResult(
            decision,
            int(getattr(usage, "prompt_token_count", 0) or 0),
            int(getattr(usage, "candidates_token_count", 0) or 0)
            + int(getattr(usage, "thoughts_token_count", 0) or 0),
        )

    async def close(self):
        await self.client.aio.aclose()
        self.client.close()


class OllamaModel(StructuredModel):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.client = httpx.AsyncClient(
            base_url=settings.ollama_base_url.rstrip("/"),
            timeout=settings.model_timeout_seconds,
            trust_env=False,
        )

    async def generate(self, history, lead, language, knowledge):
        response = await self.client.post(
            "/api/chat",
            json={
                "model": self.settings.ollama_model,
                "stream": False,
                "format": Decision.model_json_schema(),
                "messages": [
                    {"role": "system", "content": self.system},
                    {"role": "user", "content": self.prompt(history, lead, language, knowledge)},
                ],
                "options": {"temperature": 0.2, "num_predict": 2048},
            },
        )
        response.raise_for_status()
        data = response.json()
        return ModelResult(
            Decision.model_validate_json(data["message"]["content"]),
            int(data.get("prompt_eval_count", 0)),
            int(data.get("eval_count", 0)),
        )

    async def close(self):
        await self.client.aclose()


def make_model(settings: Settings):
    if settings.llm_provider == "gemini_paid":
        return GeminiModel(settings)
    if settings.llm_provider == "ollama":
        return OllamaModel(settings)
    return MockModel()
