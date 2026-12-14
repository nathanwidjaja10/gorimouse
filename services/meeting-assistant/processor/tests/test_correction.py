"""Selective correction, word diff, segment merging and PDF. No network."""
import pytest

from app import corrector, llm, pdfexport, textdiff, whisper_local


class Fake:
    """Fake provider: returns predetermined corrections."""
    def __init__(self, name="local", fixes=None, fail=False):
        self.name, self._fixes, self.fail, self.calls = name, fixes or [], fail, 0

    def available(self):
        return True

    def fixes(self, prompt, audio):
        self.calls += 1
        if self.fail:
            raise RuntimeError("down")
        return llm.FixList(fixes=[llm.Fix(id=i, corrected=t) for i, t in self._fixes]), \
            {"provider": self.name, "model": "m-" + self.name, "prompt_tokens": 10, "output_tokens": 5, "latency_s": 0.1}


@pytest.fixture(autouse=True)
def _reset():
    corrector.reset_cooldowns()
    yield
    corrector.reset_cooldowns()


def units(*texts):
    return [{"t": i * 3.0, "end": i * 3.0 + 2.5, "speaker": "Speaker", "text": t, "source": "whisper", "caption_text": None} for i, t in enumerate(texts)]


def test_word_diff_marks_replacements():
    ops = textdiff.word_diff("this is really a conserve for the main team", "This is really a concern for the main team")
    assert ("replace", ["conserve"], ["concern"]) in ops
    assert textdiff.changed_words("a b c", "a b c") == 0
    assert textdiff.changed_words("a b c", "a x c") == 1  # one original word replaced
    assert textdiff.changed_words("a b c", "a c") == 1  # one word deleted
    assert textdiff.changed_words("a c", "a b c") == 1  # one word added


def test_accept_rejects_paraphrase_numbers_and_length():
    assert corrector.accept("we will review the planing tomorrow", "we will review the planning tomorrow")[0]
    assert corrector.accept("a b c", "a b c")[1] == "same"
    assert not corrector.accept("the price is 500 dollars", "the price is 800 dollars")[0]  # numbers changed
    assert not corrector.accept("one two three four five six", "one")[0]  # too short
    assert not corrector.accept("we will discuss the budget tomorrow morning", "let us talk about team tasks division later")[0]  # paraphrase


def test_accept_blocks_dropped_clauses_and_invented_text():
    assert not corrector.accept("the server handles the machine learning model, the server needs some time", "the server handles the machine learning model")[0]
    assert not corrector.accept("yes the question was answered by the sir", "the information we have yes the question was answered by the sir")[0]
    assert corrector.accept("let us start the sprint evaluashun today", "let us start the sprint evaluation today")[0]
    assert corrector.accept("we deployed cube ernetes yesterday", "we deployed Kubernetes yesterday")[0]  # replacing 2 words with 1 is fine


def test_correct_applies_valid_and_keeps_original():
    u = units("the new sprint planing starts today", "this is already correct", "that is our main conserve")
    prov = Fake(fixes=[(0, "the new sprint planning starts today"), (2, "that is our main concern"), (1, "this is already correct")])
    out, st = corrector.correct(u, providers=[prov])
    assert out[0]["text"] == "the new sprint planning starts today" and out[0]["caption_text"] == "the new sprint planing starts today"
    assert out[1]["caption_text"] is None  # unchanged
    assert st["changed"] == 2 and st["providers"] == {"local": 1} and st["failed_batches"] == 0
    assert u[0]["text"] == "the new sprint planing starts today"  # the input is not modified


def test_correct_rejects_bad_fix_but_keeps_good_one():
    u = units("the price is 500 dollars", "the new sprint planing starts today")
    out, st = corrector.correct(u, providers=[Fake(fixes=[(0, "the price is 800 dollars"), (1, "the new sprint planning starts today"), (99, "x")])])
    assert out[0]["text"] == "the price is 500 dollars" and out[1]["text"] == "the new sprint planning starts today"
    assert st["rejected"] == {"numbers changed": 1, "unknown id": 1}


def test_failing_provider_falls_through_then_cooldown_skips_it():
    bad, good = Fake("gemini", fail=True), Fake("local", fixes=[(0, "the new sprint planning starts today")])
    out, st = corrector.correct(units("the new sprint planing starts today"), providers=[bad, good])
    assert out[0]["text"] == "the new sprint planning starts today" and st["providers"] == {"local": 1} and "gemini: down" in st["errors"][0]
    out, st = corrector.correct(units("the new sprint planing starts today"), providers=[bad, good])
    assert bad.calls == 1  # in cooldown: not tried again


def test_all_providers_fail_returns_raw_text():
    u = units("raw text")
    out, st = corrector.correct(u, providers=[Fake(fail=True)])
    assert out == u and st["failed_batches"] == 1 and st["changed"] == 0
    out, st = corrector.correct(u, providers=[])
    assert out == u and st["failed_batches"] == 1


def test_batches_split_by_size():
    b = corrector.batches([{"text": "x" * 1500}, {"text": "y" * 1500}, {"text": "z" * 1500}], max_chars=3000)
    assert [len(x) for x in b] == [2, 1]


def test_merge_segments_keeps_original_of_corrected_parts():
    u = units("hello everyone", "this conserve", "another sentence")
    u[1]["text"], u[1]["caption_text"] = "this concern", "this conserve"
    merged = whisper_local.merge_segments(u)
    assert len(merged) == 1
    assert merged[0]["text"] == "hello everyone this concern another sentence"
    assert merged[0]["caption_text"] == "hello everyone this conserve another sentence"
    # without corrections: no original text
    assert whisper_local.merge_segments(units("a", "b"))[0]["caption_text"] is None
    # a long pause separates paragraphs
    far = units("a", "b"); far[1]["t"] = 100
    assert len(whisper_local.merge_segments(far)) == 2


def test_pdf_markup_and_document():
    mk = pdfexport.diff_markup("so conserve about <main> & more", "so concern about <main> & more")
    assert "<strike>" in mk and "concern" in mk and "&lt;main&gt;" in mk and "&amp;" in mk  # safe from stray markup
    import json, time
    m = {"title": "Test meeting", "created_at": time.time(), "duration_sec": 65, "source": "tab", "note": None,
         "summary": json.dumps({"topic": "Topic", "executive_summary": "Short.", "key_points": ["a", "b"], "key_decisions": [], "action_items": []})}
    pdf = pdfexport.build_pdf(m, [{"t": 0, "speaker": "Speaker", "text": "this concern", "source": "whisper", "caption_text": "this conserve"}], {"models": ["x"]})
    assert pdf.startswith(b"%PDF") and len(pdf) > 3000
    # an old summary (without topic/key_points) and a meeting without a summary must not break the PDF
    m2 = dict(m, summary=json.dumps({"executive_summary": "Old.", "key_decisions": ["d"], "action_items": []}))
    assert pdfexport.build_pdf(m2, [], {}).startswith(b"%PDF")
    assert pdfexport.build_pdf(dict(m, summary=None, note="Failed"), [], {}).startswith(b"%PDF")


def test_batch_size_follows_first_provider():
    assert corrector.GeminiProvider.max_chars > corrector.OllamaProvider.max_chars
    big = units(*["x" * 400] * 30)  # 12,000 characters
    _, st = corrector.correct(big, providers=[Fake()])  # fake provider: default size 3,500 -> several batches
    assert st["providers"]["local"] >= 3

    class Wide(Fake):
        max_chars = 20000
    _, st = corrector.correct(big, providers=[Wide()])
    assert st["providers"]["local"] == 1
