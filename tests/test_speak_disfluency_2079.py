"""#2079: speak mode accepts --clean-disfluency (same flag, same cleaner as listen mode, off by default)."""
from tinglongwu.asr import Transcript
from tinglongwu.disfluency import DisfluencyTranslator
from tinglongwu.reverse import args
from tinglongwu.reverse.confirm import back_translate
from tinglongwu.reverse.logic import CleanedASR
from tinglongwu.translate import Translation

STUTTER = "我我我想想想看一下 log"


class MtStub:
    takes_context = True

    def __init__(self):
        self.seen, self.history, self._pair, self.glossary = [], [], None, None

    def translate(self, text, src, tgt, context=None):
        self.seen.append((text, src, tgt))
        self._pair = (src, tgt)
        return Translation(None, text)


class Asr:
    def transcribe(self, audio):
        return Transcript(STUTTER, "zh", 0.1, -0.2)


def _flag(argv):
    return args.build_parser().parse_args(argv).clean_disfluency


def test_flag_same_choices_and_help_as_listen_mode_off_by_default():
    assert _flag([]) is None
    assert _flag(["--clean-disfluency"]) == "rules"
    assert _flag(["--clean-disfluency", "llm"]) == "llm"
    sp = {x.dest: x for x in args.build_parser()._actions}["clean_disfluency"]
    from tinglongwu.disfluency import CLEAN_ARG
    assert sp.help == CLEAN_ARG["help"] and list(sp.choices) == ["rules", "llm"]


def test_stuttered_zh_line_reaches_mt_cleaned_with_flag_and_unchanged_without():
    mt = MtStub()
    wrapped = DisfluencyTranslator(mt, "rules", only_src="zh")
    asr = CleanedASR(Asr(), wrapped.clean_line, "zh")
    shown = asr.transcribe(None).text  # what speak mode prints / logs
    assert shown == "我想看一下 log"
    assert wrapped.translate(shown, "zh", "en").text == "我想看一下 log"
    assert mt.seen == [("我想看一下 log", "zh", "en")]  # cleaned once, the shown line is the translated line
    assert len(wrapped.clean_ms) == 1
    plain = MtStub()
    plain.translate(Asr().transcribe(None).text, "zh", "en")
    assert plain.seen == [(STUTTER, "zh", "en")]


def test_raw_line_goes_through_translator_cleaner_too():
    mt = MtStub()
    DisfluencyTranslator(mt, "rules", only_src="zh").translate(STUTTER, "zh", "ru")
    assert mt.seen == [("我想看一下 log", "zh", "ru")]


def test_back_translation_is_not_cleaned_and_keeps_engine_state():
    mt = MtStub()
    wrapped = DisfluencyTranslator(mt, "rules", only_src="zh")
    assert back_translate(wrapped, "очень очень хорошо", "ru", "zh") == "очень очень хорошо"
    assert mt.seen == [("очень очень хорошо", "ru", "zh")]
    assert mt._pair is None  # restored on the engine itself, not on the wrapper
