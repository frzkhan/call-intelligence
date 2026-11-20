from callintel.pipeline.align import UNKNOWN_SPEAKER, assign_speakers
from callintel.pipeline.asr import AsrResult, Segment, Word
from callintel.pipeline.diarize import Turn


def _asr(*segs):
    return AsrResult("", "ur", [Segment(ws[0].start, ws[-1].end, "".join(w.text for w in ws), None, list(ws))
                                for ws in segs], 0.0)


def test_words_follow_speaker_turns():
    asr = _asr([Word(0.0, 0.5, " salam", 0.9), Word(0.6, 1.0, " ji", 0.8), Word(1.6, 2.0, " haan", 0.7)])
    turns = [Turn(0.0, 1.2, "SPEAKER_01"), Turn(1.5, 2.5, "SPEAKER_00")]
    utts = assign_speakers(asr, turns)
    assert [(u.speaker, u.text) for u in utts] == [("SPEAKER_01", "salam ji"), ("SPEAKER_00", "haan")]
    assert abs(utts[0].confidence - 0.85) < 1e-6


def test_word_outside_turns_goes_to_nearest():
    asr = _asr([Word(3.0, 3.2, " ok")])
    utts = assign_speakers(asr, [Turn(0, 1, "A"), Turn(2.5, 2.9, "B")])
    assert utts[0].speaker == "B"


def test_no_diarization_marks_unknown():
    utts = assign_speakers(_asr([Word(0, 1, " x")]), [])
    assert utts[0].speaker == UNKNOWN_SPEAKER


def test_long_monologue_split_at_segment_boundary():
    seg1 = [Word(float(i), i + 0.5, f" w{i}") for i in range(0, 15)]
    seg2 = [Word(float(i), i + 0.5, f" w{i}") for i in range(15, 30)]
    utts = assign_speakers(_asr(seg1, seg2), [Turn(0, 31, "A")], max_len=10)
    assert len(utts) == 2 and utts[1].words[0].text == " w15"
