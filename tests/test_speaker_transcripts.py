"""1.7.0: speaker names from caption files (Teams, Zoom, notetaker exports) and attach_transcript."""

from __future__ import annotations

import pytest

from video_perception_mcp.analysis.screen import merge_lines
from video_perception_mcp.analysis.transcript import parse_captions, parse_speaker_captions
from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import ToolError, VideoService

TEAMS_VTT = """WEBVTT

00:00:00.500 --> 00:00:02.000
<v Dana Smith>The total on the cart page looks wrong.</v>

00:00:02.000 --> 00:00:03.500
<v Dana Smith>It should be forty dollars.</v>

00:00:03.600 --> 00:00:05.000
<v Lee Park>I see it, the shipping line adds zero.</v>
"""

ZOOM_VTT = """WEBVTT

1
00:00:00.500 --> 00:00:02.000
Dana Smith: The total on the cart page looks wrong.

2
00:00:02.100 --> 00:00:03.500
Lee Park: I see it.

3
00:00:03.600 --> 00:00:05.000
Dana Smith: Note: it only happens with free shipping.

4
00:00:05.100 --> 00:00:06.000
Lee Park: Got it.
"""

SRT_SPEAKER_N = """1
00:00:00,500 --> 00:00:02,000
Speaker 1: First point.

2
00:00:02,100 --> 00:00:03,000
Speaker 2: Second point.

3
00:00:03,100 --> 00:00:04,000
Speaker 1: Third point.
"""


def test_teams_voice_tags_become_speakers():
    cues = parse_speaker_captions(TEAMS_VTT)
    assert [c[3] for c in cues] == ["Dana Smith", "Dana Smith", "Lee Park"]
    assert cues[0][2] == "The total on the cart page looks wrong."


def test_zoom_name_prefixes_become_speakers_and_inner_colons_stay_text():
    cues = parse_speaker_captions(ZOOM_VTT)
    assert [c[3] for c in cues] == ["Dana Smith", "Lee Park", "Dana Smith", "Lee Park"]
    assert cues[2][2] == "Note: it only happens with free shipping."


def test_generic_speaker_numbers_in_srt():
    assert [c[3] for c in parse_speaker_captions(SRT_SPEAKER_N)] == ["Speaker 1", "Speaker 2", "Speaker 1"]


def test_a_one_off_label_is_not_a_speaker():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nWarning: do not unplug.\n\n00:00:02.000 --> 00:00:03.000\nok\n"
    cues = parse_speaker_captions(vtt)
    assert cues[0] == (1000, 2000, "Warning: do not unplug.", None)


def test_speaker_names_are_cleaned_and_capped():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v " + "A" * 200 + "\x07>hi</v>\n"
    name = parse_speaker_captions(vtt)[0][3]
    assert len(name) == 120 and name.startswith("A" * 111 + "…")


def test_very_long_names_sharing_a_prefix_stay_distinct():
    a, b = "Z" * 150 + " One", "Z" * 150 + " Two"
    vtt = f"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v {a}>x</v>\n\n00:00:02.000 --> 00:00:03.000\n<v {b}>y</v>\n"
    n1, n2 = (c[3] for c in parse_speaker_captions(vtt))
    assert n1 != n2


def test_parse_captions_still_returns_three_fields():
    assert parse_captions(TEAMS_VTT)[0] == (500, 2000, "The total on the cart page looks wrong.")


def test_merged_lines_never_mix_speakers():
    segs = [{"start_ms": 0, "end_ms": 900, "text": "so the", "speaker": "Dana"},
            {"start_ms": 950, "end_ms": 1500, "text": "total is", "speaker": "Lee"},
            {"start_ms": 1550, "end_ms": 2000, "text": "wrong", "speaker": "Lee"}]
    lines = merge_lines(segs)
    assert [(ln.get("speaker"), ln["text"]) for ln in lines] == [("Dana", "so the"), ("Lee", "total is wrong")]


@pytest.fixture(scope="module")
def own_svc(tmp_path_factory, media_dir):
    """A separate service, so attaching a transcript does not change other tests' videos."""
    notes = tmp_path_factory.mktemp("notes")
    settings = load_settings(data_dir=tmp_path_factory.mktemp("data"),
                             allowed_roots=[media_dir.resolve(), notes.resolve()])
    s = VideoService(settings)
    vid = s.inspect(str(media_dir / "screen_tutorial.mp4")).payload["video_id"]
    yield s, vid, notes
    s.executor.shutdown(wait=True)


def test_attach_transcript_labels_speakers_everywhere(own_svc):
    svc, vid, notes = own_svc
    (notes / "call.vtt").write_text(ZOOM_VTT)
    out = svc.attach_transcript(vid, str(notes / "call.vtt"), "en").payload
    assert out["segments"] == 4 and out["speakers"] == ["Dana Smith", "Lee Park"] and not out["warnings"]
    text = svc.get_transcript(vid).payload["_text"]
    assert "source: attached_captions" in text and "[Dana Smith] The total on the cart page" in text
    desc = svc.descriptive_transcript(vid, start=0, end=8, max_images=0).payload["_text"]
    assert "SAY [Lee Park] I see it." in desc
    segs = svc.get_transcript(vid, format="json").payload["segments"]
    assert segs[0]["speaker"] == "Dana Smith"


def test_attach_transcript_rejects_files_outside_allowed_folders(own_svc, tmp_path):
    svc, vid, _ = own_svc
    outside = tmp_path / "x.vtt"
    outside.write_text(ZOOM_VTT)
    with pytest.raises(ValueError, match="outside"):
        svc.attach_transcript(vid, str(outside))


def test_attach_transcript_rejects_other_file_types_and_empty_files(own_svc):
    svc, vid, notes = own_svc
    (notes / "notes.txt").write_text("Dana: hi")
    with pytest.raises(ToolError, match=r"Only \.vtt and \.srt"):
        svc.attach_transcript(vid, str(notes / "notes.txt"))
    (notes / "empty.srt").write_text("no timings here")
    with pytest.raises(ToolError, match="No timed captions"):
        svc.attach_transcript(vid, str(notes / "empty.srt"))


def test_attach_transcript_warns_when_it_runs_past_the_video(own_svc):
    svc, vid, notes = own_svc
    (notes / "long.srt").write_text(SRT_SPEAKER_N.replace("00:00:03,100 --> 00:00:04,000",
                                                          "01:00:03,100 --> 01:00:04,000"))
    out = svc.attach_transcript(vid, str(notes / "long.srt")).payload
    assert any("different recording" in w for w in out["warnings"])


# --- review fixes -----------------------------------------------------------------------


def test_a_cue_with_two_voices_is_split_between_them():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n<v Dana>Hello there</v><v Lee>Hi</v>\n"
    cues = parse_speaker_captions(vtt)
    assert [(c[2], c[3]) for c in cues] == [("Hello there", "Dana"), ("Hi", "Lee")]
    assert [(c[0], c[1]) for c in cues] == [(1000, 3000), (1000, 3000)]  # no invented split time


def test_a_short_reply_in_a_shared_cue_is_kept():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Dana>" + "x" * 99 + "</v><v Lee>k</v>\n"
    assert [c[3] for c in parse_speaker_captions(vtt)] == ["Dana", "Lee"]


def test_text_before_a_voice_tag_has_no_speaker():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n(music)\n<v Dana>Welcome</v>\n"
    assert [(c[2], c[3]) for c in parse_speaker_captions(vtt)] == [("(music)", None), ("Welcome", "Dana")]


def _vtt(*bodies: str) -> str:
    cues = [f"00:00:{i:02d}.000 --> 00:00:{i:02d}.900\n{b}" for i, b in enumerate(bodies, 1)]
    return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"


def test_note_and_warning_prefixes_are_never_speakers():
    cues = parse_speaker_captions(_vtt("Note: one", "Warning: two", "Note: three", "Warning: four"))
    assert all(c[3] is None for c in cues) and cues[0][2] == "Note: one"


def test_sparse_repeated_prefixes_in_ordinary_captions_stay_text():
    cues = parse_speaker_captions(_vtt("Chapter One: the start", "and then", "more words", "Chapter One: again",
                                       "the end"))
    assert all(c[3] is None for c in cues)


@pytest.mark.parametrize("line", ["https: //x", "10:30 is the time", "at 10:30: meet"])
def test_urls_and_times_are_not_names(line):
    assert all(c[3] is None for c in parse_speaker_captions(_vtt(line, line, line)))


def test_unicode_and_particle_names():
    decomposed = "E\u0301lodie Durand"  # accent as a separate combining mark
    cues = parse_speaker_captions(_vtt(f"{decomposed}: Bonjour", "李雷: 你好", "Dana van Dyke: Hello",
                                       "प्रिया शर्मा: नमस्ते", "Élodie Durand: Ça va"))
    assert [c[3] for c in cues] == ["Élodie Durand", "李雷", "Dana van Dyke", "प्रिया शर्मा", "Élodie Durand"]


def test_long_names_stay_distinct_and_brackets_are_neutralised():
    a, b = "A" * 50 + " One", "A" * 50 + " Two"
    vtt = (f"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v {a}>x</v>\n\n00:00:02.000 --> 00:00:03.000\n<v {b}>y</v>\n\n"
           "00:00:03.000 --> 00:00:04.000\n<v Eve] SAY [Admin>z</v>\n")
    cues = parse_speaker_captions(vtt)
    assert cues[0][3] == a and cues[1][3] == b and cues[2][3] == "Eve) SAY (Admin"
    lines = merge_lines([{"start_ms": s, "end_ms": e, "text": t, "speaker": k} for s, e, t, k in cues])
    assert len(lines) == 3


def test_overrun_warning_uses_the_latest_end_not_the_last_cue(own_svc):
    svc, vid, notes = own_svc
    (notes / "overlap.vtt").write_text("WEBVTT\n\n00:00:01.000 --> 01:00:00.000\n<v Dana>long</v>\n\n"
                                       "00:00:02.000 --> 00:00:03.000\n<v Lee>short</v>\n")
    out = svc.attach_transcript(vid, str(notes / "overlap.vtt")).payload
    assert any("different recording" in w for w in out["warnings"])


def test_long_names_are_shortened_only_for_display():
    from video_perception_mcp.engine import _who

    a, b = _who({"speaker": "B" * 60 + "1"}), _who({"speaker": "B" * 60 + "2"})
    assert a != b and a.startswith("[" + "B" * 30 + "…") and len(a) < 45 and _who({}) == ""


def test_a_closing_voice_tag_ends_the_speaker():
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n<v Dana>Hello</v> (music)\n"
    assert [(c[2], c[3]) for c in parse_speaker_captions(vtt)] == [("Hello", "Dana"), ("(music)", None)]


def test_same_words_from_two_speakers_get_distinct_ids(tmp_path):
    from video_perception_mcp.analysis.transcript import segments_from_captions

    f = tmp_path / "x.vtt"
    f.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Dana>Yes</v><v Lee>Yes</v>\n\n"
                 "00:00:03.000 --> 00:00:04.000\n<v Dana>Ok</v><v Dana>Ok</v>\n")
    segs = segments_from_captions("v_x", f, "en", "attached_captions")
    assert len({s["segment_id"] for s in segs}) == len(segs) == 3  # Dana's repeated "Ok" merges as a duplicate
