"""Phase 5B.2: the optional AI-assisted advisory provider.

What it may do: read the free text of a citizen report and suggest labels and a one-sentence summary, and put an operational alert into
plain words. What it may NOT do, by construction:

  * It is never an input to a rule. `verification_rules` does not import this module and receives no advisory field.
  * Its output is sanitised to a fixed vocabulary of labels and a short plain text. It has no field that could carry a decision,
    a quantity, an identity or a receipt, and `sanitise` drops anything else.
  * It cannot approve stock, demand, identities or delivery receipts. The only thing the application does with its output is store
    it next to the record as `advisory`, and show it to an officer labelled as such.

The application works without it. The default provider is `RulesAdvisory`: fixed keyword rules, no model, no network, no cost. A hosted
model provider (Amazon Bedrock) is declared so the seam is visible, but it is not enabled in this release: choosing it reports
"unavailable" and the keyword rules answer instead. No paid service is called by this module.
"""

import os
import re

VOCAB = ("exposure_cold", "children", "elderly", "injured_or_sick", "pregnant", "large_group", "needs_shelter", "needs_blankets", "unclear_location")
MAX_TEXT = 300

KEYWORDS = {
    "exposure_cold": ("cold", "freezing", "shivering", "no blanket", "sleeping outside", "open air"),
    "children": ("child", "children", "kid", "kids", "infant", "baby"),
    "elderly": ("elderly", "old man", "old woman", "aged", "senior"),
    "injured_or_sick": ("injured", "sick", "unwell", "fever", "wound"),
    "pregnant": ("pregnant",),
}


class ProviderUnavailable(Exception):
    pass


def sanitise(raw):
    """Only a fixed vocabulary of labels and a short plain-text summary survive. Any other key (a decision, a quantity, a status) is dropped."""
    raw = raw if isinstance(raw, dict) else {}
    labels = [x for x in (raw.get("labels") or []) if isinstance(x, str) and x in VOCAB]
    summary = raw.get("summary")
    summary = re.sub(r"[^\w\s.,;:()'/%&+\-]", "", summary)[:MAX_TEXT].strip() if isinstance(summary, str) else ""
    return {"labels": sorted(set(labels)), "summary": summary, "advisory": True}


class Advisory:
    name = "none"
    label = "No advisory provider"
    external = False
    paid = False

    def classify_report(self, text):
        raise ProviderUnavailable(self.label)

    def explain_alert(self, evaluation):
        raise ProviderUnavailable(self.label)


class RulesAdvisory(Advisory):
    name = "keyword-rules"
    label = "Built-in keyword rules (no AI model, no network)"

    def classify_report(self, report):
        text = " ".join(str(report.get(k) or "") for k in ("notes", "landmark", "area")).casefold()
        labels = [lab for lab, words in KEYWORDS.items() if any(re.search(r"\b" + re.escape(w) + r"\b", text) for w in words)]
        if (report.get("people") or 0) >= 10:
            labels.append("large_group")
        if report.get("assistance") in ("shelter", "both"):
            labels.append("needs_shelter")
        if report.get("assistance") in ("blankets", "both"):
            labels.append("needs_blankets")
        if not report.get("area") or len(str(report.get("landmark") or "")) < 3:
            labels.append("unclear_location")
        summary = (f"{report.get('people', '?')} people reported near {report.get('landmark', 'an unnamed landmark')} in {report.get('area', 'an unknown area')}"
                   f" ({', '.join(l.replace('_', ' ') for l in sorted(set(labels))) or 'no special signs in the text'}).")
        return sanitise({"labels": labels, "summary": summary})

    def explain_alert(self, evaluation):
        failed = [r for r in evaluation.get("rules", []) if not r.get("passed") and r.get("on_fail") != "info"]
        text = (f"{evaluation.get('kind', 'record').replace('_', ' ').capitalize()}: {evaluation.get('decision', '').replace('_', ' ')}. "
                + (" ".join(r["detail"] for r in failed[:2]) if failed else "Every rule passed."))
        return sanitise({"labels": [], "summary": text})


class BedrockAdvisory(Advisory):
    name = "bedrock"
    label = "Amazon Bedrock (declared, not enabled in this release)"
    external = True
    paid = True

    def classify_report(self, report):
        raise ProviderUnavailable("A hosted model is not enabled in this release. No request was sent.")

    explain_alert = classify_report


def choose(env=None):
    env = os.environ if env is None else env
    wanted = (env.get("WARMLINK_AI_PROVIDER") or "none").strip().lower()
    if wanted == "bedrock":
        return BedrockAdvisory()   # reports itself unavailable; callers fall back to RulesAdvisory
    return RulesAdvisory()


def advise(provider, report):
    """(advice dict, provider name). Falls back to the keyword rules when the chosen provider is unavailable. Never raises."""
    try:
        return provider.classify_report(report), provider.name
    except ProviderUnavailable:
        fallback = RulesAdvisory()
        return fallback.classify_report(report), fallback.name
    except Exception:
        fallback = RulesAdvisory()
        return fallback.classify_report(report), fallback.name
