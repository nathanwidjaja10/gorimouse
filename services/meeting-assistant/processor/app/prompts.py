"""Gemini prompts. Strict rules so the model does not invent content.

Transcripts always stay in the language that was actually spoken. Only the summary language can be
steered, through the optional SUMMARY_LANGUAGE setting (default: the language of the transcript)."""
from __future__ import annotations

from .config import cfg

RULES_CORRECT = """You are an editor of meeting transcripts.
You receive automatic Google Meet captions: speaker name, approximate time (minutes:seconds from the start of the chunk) and text.
You also receive the audio of the same chunk. Treat the audio as the source of truth.
Rules:
1. Keep the order, the number of utterances and the speaker names exactly as in the captions. Do not replace, merge, split or add utterances.
2. Fix only mishearings, spelling, terminology, names and punctuation. Keep the language that was spoken: do not summarize, translate or change the style of speech.
   Meetings often mix languages. Words spoken in another language (for example deadline, sprint, staging, API) are written with their correct original spelling, not adapted to the main language and not replaced by a similar-sounding word from it.
3. If a passage is unclear, keep the caption version. Do not invent content. Do not change numbers, dates or amounts unless they are clearly wrong.
4. Return JSON that matches the schema: a list of utterances, each with speaker and text, in the same order as the captions."""

RULES_AUDIO_ONLY = """Transcribe this meeting recording faithfully, word for word.
Transcribe in the language that is spoken. Do not translate. If speakers switch languages, keep each passage in the language it was spoken in.
Meetings often mix languages. Words spoken in another language (for example deadline, sprint, staging, API) are written with their correct original spelling.
One utterance = one speaking turn of one person. Set 'start' to the start time of the utterance in MM:SS format, counted from the start of this recording.
Speaker labels: 'Speaker 1', 'Speaker 2' and so on, based on differences in voice.
Write unclear passages as '[unclear]'. Do not invent content. Ignore music, notification sounds and silence.
Return JSON that matches the schema: a list of utterances, each with speaker, text and start."""

RULES_SUMMARY = """You are a meeting-notes assistant. From the transcript below, write a summary.
{language_rule}
Rules: do not invent anything. Fill assignee only when a person is clearly named for that task. Fill due_date only when a deadline is clearly stated (write it as it was spoken). Otherwise use null.
Labels such as 'Speaker 1' come from automatic voice separation and can be wrong: do not infer who the person is unless the conversation says so.
Return JSON: topic (the meeting theme, one short line), executive_summary (2-4 sentences), key_points (5-10 concise points with the most important things discussed, one sentence each), key_decisions (list of decisions; empty if none), action_items (task, assignee, due_date; empty if none)."""


def language_rule() -> str:
    """Which language the summary is written in: SUMMARY_LANGUAGE if set, otherwise the transcript's own."""
    lang = cfg().summary_language
    if lang:
        return f"Write the summary in {lang}, whatever language the transcript is in."
    return "Write the summary in the same language as the transcript (the language mostly spoken in the meeting)."


def mmss(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def glossary_block(glossary: str) -> str:
    g = (glossary or "").strip()
    if not g:
        return ""
    limit = cfg().glossary_prompt_chars
    if len(g) > limit:  # cut at a line boundary so no term is split in half
        g = g[:limit].rsplit("\n", 1)[0] if "\n" in g[:limit] else g[:limit]
    return f"\n\nImportant terms, names and abbreviations for this meeting (use these spellings when you hear them):\n{g}"


def correct_prompt(captions: list[dict], chunk_start: float, glossary: str) -> str:
    block = "\n".join(f"[{mmss(c['t'] - chunk_start)}] {c['speaker']}: {c['text']}" for c in captions)
    return RULES_CORRECT + glossary_block(glossary) + "\n\nCaptions:\n" + block


def audio_prompt(glossary: str, prev_speakers: list[str], prev_tail: list[dict]) -> str:
    p = RULES_AUDIO_ONLY + glossary_block(glossary)
    if prev_speakers:
        p += "\n\nContext from the previous chunk (do not transcribe it again, it is only for consistent labels):"
        p += "\nSpeakers seen so far: " + ", ".join(prev_speakers) + ". Use the same label when the voice is the same; use a new label only for a genuinely new voice."
        if prev_tail:
            p += "\nLast utterances before this chunk:\n" + "\n".join(f"{u['speaker']}: {u['text']}" for u in prev_tail)
    return p


FOCUS_RULES = """

Additional focus from the meeting organizer (follow it, but all rules above, especially the ban on inventing content, still apply):
{focus}

For this focus, fill custom_sections: a list of sections, each with a title and items. Choose sections that fit the focus above.
Each item: title (short), detail (complete: explanation, steps, conditions, answers), example (a concrete example case that was mentioned in the meeting, null if there is none), at (the time the topic started, in exactly the format of the time markers in the transcript).
Record ALL relevant items completely; do not cap the number and do not merge items with different topics. For Q&A: title = the question, detail = the answer that was actually given; for an unanswered question write "Not answered" in detail.
Only record what was actually discussed. Do not create a section that has no content in the transcript. Do not invent example cases: fill example only when the meeting mentioned one."""


def summary_prompt(title: str, glossary: str, transcript: str, focus: str = "") -> str:
    f = (focus or "").strip()
    focus_block = FOCUS_RULES.format(focus=f[:1500]) if f else ""
    rules = RULES_SUMMARY.format(language_rule=language_rule())
    return rules + focus_block + glossary_block(glossary) + f"\n\nMeeting title: {title}\n\nTranscript:\n" + transcript
