"""#2073: acronym respelling before English TTS (behaviour: import and call)."""
from tinglongwu.reverse import tts_acronyms as ta
from tinglongwu.reverse.tts_client import TTSClient


def test_shipped_map_has_at_least_15_terms_and_is_parsed_from_the_data_file():
    m = ta.load_map()
    assert len(m) >= 15
    assert m["KASAN"] == "kay-ay-san" and m["DFS"] == "D F S"


def test_respell_replaces_whole_words_only():
    assert ta.respell("add KASAN and check DFS") == "add kay-ay-san and check D F S"
    assert ta.respell("KASAN's report, UAF.") == "kay-ay-san's report, UAF."
    assert ta.respell("DFSX and xDFS and kasan") == "DFSX and xDFS and kasan"


def test_text_without_acronyms_is_unchanged():
    s = "Please restart the service after the update."
    assert ta.respell(s) == s


def test_non_english_is_unchanged():
    assert ta.respell("KASAN とは", "ja") == "KASAN とは"


def test_parse_map_ignores_comments_blanks_and_bad_lines():
    m = ta.parse_map("# c\n\nFOO\tf-o-o\nbad line\nFOO\tdup\n")
    assert m == {"FOO": "f-o-o"}


def test_custom_map_and_longest_key_first():
    m = {"MU": "moo", "MU-MIMO": "m u mimo"}
    assert ta.respell("use MU-MIMO or MU", mapping=m) == "use m u mimo or moo"


def test_client_speak_sends_respelled_text():
    sent = []

    class _In:
        def write(self, b):
            sent.append(b)

        def flush(self):
            pass

    class _Out:
        def readline(self):
            return b'{"t": "done"}\n'

    class _P:
        stdin, stdout = _In(), _Out()

    c = TTSClient.__new__(TTSClient)
    c.engine, c.speaker, c.lang, c.proc, c._n = "kokoro", 4, "en", _P(), 0
    list(c.speak("add KASAN", "en"))
    assert b"add kay-ay-san" in sent[0]
