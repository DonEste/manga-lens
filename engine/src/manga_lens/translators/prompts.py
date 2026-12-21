"""Instructions and settings that shape the prompt sent to the model. ``{language}`` is the English name of the target."""
from __future__ import annotations

from dataclasses import dataclass

BASE_TEMPLATE = (
    "Translate the manga text in each message into {language}. Each message is a page's texts as a "
    "JSON object, numbered in reading order: translate only the values, and never alter the "
    "structure or the keys. Output only the translated JSON, without any explanation."
)

NATURAL_TEMPLATE = (
    BASE_TEMPLATE
    + " Write natural, colloquial {language} as spoken in manga dialogue. Translate what each line means "
    "in its situation, not word by word: interjections, cries of pain, sentence-final particles and "
    "rhetorical questions should become the {language} expression a speaker would actually use. "
    "Use the surrounding lines to decide who is speaking to whom and what is being talked about. "
    "Keep each translation short enough for a speech bubble."
)

# For instruction-tuned general models (Gemma, Qwen...): more context about the job, plus the target language's own
# notes (``Language.prompt_notes``). Small translation-only models do better with "base".
MANGA_TEMPLATE = (
    "You are an expert manga translator from Japanese into natural {language}.\n"
    "Each message is one manga page: a JSON object whose values are the speech bubbles in reading order. "
    "Translate only the values and keep exactly the same keys; output only the JSON.\n"
    "Rules:\n"
    "- Read the whole page first. Work out who is speaking to whom, their gender, and what is happening, then "
    "translate what each line means in that situation, not word by word.\n"
    "- Write the way a {language}-speaking manga character would say it: short, spoken, emotional. Keep each line "
    "about as long as the original so it fits the bubble.\n"
    "- Names: write Japanese names in Hepburn romaji in the order given. Drop honorifics like -san, -chan and -kun.\n"
    "- If a sentence is split over several bubbles, split the translation the same way so each bubble continues "
    "the previous one.\n"
    "- Never add explanations, notes or Japanese characters."
)

TEMPLATES = {"base": BASE_TEMPLATE, "natural": NATURAL_TEMPLATE, "manga": MANGA_TEMPLATE}

GLOSSARY_HEADER = "Glossary (use exactly these {language} renderings for these terms):"


def instruction_for(name: str, language: str, notes: str = "") -> str | None:
    """The system prompt for a named template; ``notes`` (the language's own rules) are added to "manga"."""
    template = TEMPLATES.get(name)
    if template is None:
        return None
    text = template.format(language=language)
    if name == "manga" and notes.strip():
        text += "\n" + notes.strip()
    return text


@dataclass(frozen=True)
class PromptVariant:
    name: str = "base"
    instruction: str = ""         # the system prompt; empty = the named template for the translator's language
    temperature: float = 0.0
    context_pages: int = 0        # earlier pages of the session shown to the model
    glossary: bool = True
    seed: int = 1234
    max_text: int = 400
