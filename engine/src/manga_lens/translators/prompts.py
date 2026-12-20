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

TEMPLATES = {"base": BASE_TEMPLATE, "natural": NATURAL_TEMPLATE}

GLOSSARY_HEADER = "Glossary (use exactly these {language} renderings for these terms):"


def instruction_for(name: str, language: str) -> str | None:
    template = TEMPLATES.get(name)
    return None if template is None else template.format(language=language)


@dataclass(frozen=True)
class PromptVariant:
    name: str = "base"
    instruction: str = ""         # the system prompt; empty = the named template for the translator's language
    temperature: float = 0.0
    context_pages: int = 0        # earlier pages of the session shown to the model
    glossary: bool = True
    seed: int = 1234
    max_text: int = 400
