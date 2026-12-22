"""Tests for services/call_transcription_service.py - the automatic,
per-call transcription + YandexGPT call-topic summary pipeline (see
services/call_transcription_relay.py for the background schedule that
drives this in production). No real network calls: zeon_client/
speechkit_client/yandexgpt_client are monkeypatched at the module level,
the same way test_yandexgpt_client.py mocks httpx.Client.post for that
client's own unit tests.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.call_record import (
    TRANSCRIPT_STATUS_CLASSIFIED,
    TRANSCRIPT_STATUS_FAILED,
    TRANSCRIPT_STATUS_TRANSCRIBED,
    CallRecord,
)
from app.models.telephony_settings import TelephonySettings
from app.services import call_transcription_service as svc
from app.services import speechkit_client, yandexgpt_client, zeon_client
from app.services.zeon_client import AudioFile, ZeonError

# MSK is UTC+3 - fixed "now" so find_pending_calls' today/yesterday window
# (see call_transcription_service.MAX_CALL_AGE_DAYS) is deterministic
# regardless of the real wall-clock date. _call()'s own default call_date
# below (2026-10-01) is "yesterday" relative to this.
NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)

TOPIC_SAMPLE = "Покраска бампера после удара"


def _settings(
    *,
    classify: bool = True,
    assess: bool = False,
    rewrite: bool = False,
    adapt: bool = False,
    poll_interval_minutes: int = 10,
) -> TelephonySettings:
    return TelephonySettings(
        id=1,
        zeon_api_url="https://zeon.example/api",
        zeon_api_key="zeon-key",
        zeon_auth="bearer",
        zeon_audio_method="get-mp3",
        yc_api_key="yc-key",
        yc_folder_id="folder-1",
        speechkit_model="general",
        speechkit_language="ru-RU",
        speechkit_timeout_min=1,
        classify_calls_enabled=classify,
        yandexgpt_model="yandexgpt-lite/latest",
        assess_quality_enabled=assess,
        transcript_rewrite_enabled=rewrite,
        transcript_adapt_enabled=adapt,
        # Generous enough that none of these tests' own (real, unmocked)
        # execution time ever trips process_pending_calls's cycle-budget
        # check - see test_process_pending_calls_stops_early_when_cycle_
        # budget_exceeded below for the one test that deliberately does.
        transcription_poll_interval_minutes=poll_interval_minutes,
    )


def _call(
    db_session: Session,
    *,
    link: str | None = "rec-link-1",
    talk_sec: int = 60,
    call_date: date = date(2026, 10, 1),
) -> CallRecord:
    call = CallRecord(
        id=uuid.uuid4(),
        provider="zeon",
        external_id=f"ext-{uuid.uuid4().hex[:8]}",
        call_date=call_date,
        occurred_at=datetime(call_date.year, call_date.month, call_date.day, 10, 0, tzinfo=UTC),
        call_type="IN",
        client="9990000001",
        operator="302",
        wait_sec=5,
        talk_sec=talk_sec,
        answered=talk_sec > 0,
        raw_payload={"link": link} if link is not None else {},
    )
    db_session.add(call)
    db_session.commit()
    db_session.refresh(call)
    return call


def _patch_happy_path(
    monkeypatch,
    *,
    topic: str = TOPIC_SAMPLE,
    quality: yandexgpt_client.QualityAssessment | None = None,
) -> None:
    monkeypatch.setattr(
        zeon_client,
        "download_audio",
        lambda settings, link, method="get-mp3": AudioFile(
            data=b"x" * 2000, content_type="audio/mpeg", filename="call.mp3"
        ),
    )
    monkeypatch.setattr(
        speechkit_client, "submit", lambda client, settings, audio, container: "op-1"
    )
    monkeypatch.setattr(speechkit_client, "is_done", lambda client, settings, op_id: True)
    monkeypatch.setattr(
        speechkit_client, "get_result", lambda client, settings, op_id: [{"raw": True}]
    )
    monkeypatch.setattr(
        speechkit_client,
        "build_utterances",
        lambda responses: [{"speaker": "Говорящий 1", "text": "Нужна покраска бампера"}],
    )
    monkeypatch.setattr(yandexgpt_client, "adapt_transcript", lambda client, settings, text: text)
    monkeypatch.setattr(yandexgpt_client, "rewrite_transcript", lambda client, settings, text: text)
    monkeypatch.setattr(
        yandexgpt_client, "summarize_call_topic", lambda client, settings, text: topic
    )
    monkeypatch.setattr(
        yandexgpt_client,
        "assess_call_quality",
        lambda client, settings, text: (
            quality
            or yandexgpt_client.QualityAssessment(
                score=7, review="Хорошо отработал, но не взял контакт."
            )
        ),
    )


def test_find_pending_calls_only_matches_answered_real_talk_zeon_calls(db_session: Session) -> None:
    real = _call(db_session, talk_sec=30)
    _call(db_session, talk_sec=0)  # missed - nothing to transcribe
    # Classified AND already quality-assessed - genuinely nothing left to do.
    fully_done = _call(db_session, talk_sec=30)
    fully_done.transcript_status = TRANSCRIPT_STATUS_CLASSIFIED
    fully_done.topic_tag = TOPIC_SAMPLE
    fully_done.quality_score = 8
    db_session.commit()

    pending = svc.find_pending_calls(db_session, limit=10, now=NOW)

    assert [c.id for c in pending] == [real.id]


def test_find_pending_calls_puts_a_previously_failed_call_after_clean_ones(
    db_session: Session,
) -> None:
    """2026-12-22: звонок, на котором SpeechKit завис, не должен каждый цикл идти первым и
    блокировать все новые звонки."""
    stuck = _call(db_session, talk_sec=30)
    stuck.transcript_error = "SpeechKit failed: timed out after 60 min"
    stuck.occurred_at = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)  # самый старый
    newer = _call(db_session, talk_sec=30)
    newest = _call(db_session, talk_sec=30)
    newest.occurred_at = datetime(2026, 10, 1, 11, 0, tzinfo=UTC)
    db_session.commit()

    pending = svc.find_pending_calls(db_session, limit=10, now=NOW)

    assert [c.id for c in pending] == [newer.id, newest.id, stuck.id]
    # лимит батча не даёт зависшему занять место новых
    assert [c.id for c in svc.find_pending_calls(db_session, limit=1, now=NOW)] == [newer.id]


def test_find_pending_calls_includes_classified_call_still_missing_quality_score(
    db_session: Session,
) -> None:
    """Happens once, right after assess_quality_enabled is turned on for the
    first time: a call classified in an earlier cycle (before that setting
    existed/was on) has no quality_score yet and must still be picked up."""
    classified_unassessed = _call(db_session, talk_sec=30)
    classified_unassessed.transcript_status = TRANSCRIPT_STATUS_CLASSIFIED
    classified_unassessed.topic_tag = TOPIC_SAMPLE
    db_session.commit()

    pending = svc.find_pending_calls(db_session, limit=10, now=NOW, assess=True)
    assert [c.id for c in pending] == [classified_unassessed.id]

    # With quality assessment off such rows are not work: they must not fill the batch and
    # starve newer calls (2026-11-18).
    assert svc.find_pending_calls(db_session, limit=10, now=NOW) == []


def test_process_pending_calls_transcribes_and_classifies(monkeypatch, db_session: Session) -> None:
    call = _call(db_session)
    _patch_happy_path(monkeypatch, topic=TOPIC_SAMPLE)

    stats = svc.process_pending_calls(db_session, _settings(classify=True), limit=10, now=NOW)

    assert stats.transcribed == 1
    assert stats.classified == 1
    assert stats.failed == 0
    assert stats.errors == 0

    db_session.refresh(call)
    assert call.transcript_status == TRANSCRIPT_STATUS_CLASSIFIED
    assert call.topic_tag == TOPIC_SAMPLE
    assert call.transcript_text == "Говорящий 1: Нужна покраска бампера"
    assert call.transcript_error is None
    assert call.is_target is True  # тема распознана - звонок целевой


def test_target_flag_follows_topic_unless_set_by_hand(monkeypatch, db_session: Session) -> None:
    from app.models.call_record import TOPIC_UNDETERMINED

    # Тема не определена - галка не ставится.
    undetermined = _call(db_session)
    _patch_happy_path(monkeypatch, topic=TOPIC_UNDETERMINED)
    svc.process_pending_calls(db_session, _settings(classify=True), limit=10, now=NOW)
    db_session.refresh(undetermined)
    assert undetermined.is_target is False

    # Галку сняли руками - тема распознана, но автоматика её не возвращает.
    manual = _call(db_session)
    manual.is_target_manual = True
    db_session.commit()
    _patch_happy_path(monkeypatch)
    svc.process_pending_calls(db_session, _settings(classify=True), limit=10, now=NOW)
    db_session.refresh(manual)
    assert manual.topic_tag == TOPIC_SAMPLE
    assert manual.is_target is False


def test_process_pending_calls_transcribes_only_when_classification_disabled(
    monkeypatch, db_session: Session
) -> None:
    call = _call(db_session)
    _patch_happy_path(monkeypatch)
    monkeypatch.setattr(
        yandexgpt_client,
        "summarize_call_topic",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not be called")),
    )

    stats = svc.process_pending_calls(db_session, _settings(classify=False), limit=10, now=NOW)

    assert stats.transcribed == 1
    assert stats.classified == 0

    db_session.refresh(call)
    assert call.transcript_status == TRANSCRIPT_STATUS_TRANSCRIBED
    assert call.topic_tag is None


def test_process_pending_calls_uses_rewrite_instead_of_adapt_when_enabled(
    monkeypatch, db_session: Session
) -> None:
    """transcript_rewrite_enabled swaps adapt_transcript (light touch-up)
    for rewrite_transcript (full paraphrase) - product ask, 2026-10-07.
    Mutually exclusive: only one of the two ever runs for a given call."""
    call = _call(db_session)
    _patch_happy_path(monkeypatch)
    monkeypatch.setattr(
        yandexgpt_client,
        "adapt_transcript",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not be called")),
    )
    monkeypatch.setattr(
        yandexgpt_client, "rewrite_transcript", lambda client, settings, text: "Переписанный текст"
    )

    stats = svc.process_pending_calls(
        db_session, _settings(classify=False, rewrite=True), limit=10, now=NOW
    )

    assert stats.transcribed == 1
    db_session.refresh(call)
    assert call.transcript_text == "Переписанный текст"
    assert call.transcript_text_raw == "Говорящий 1: Нужна покраска бампера"


def test_process_pending_calls_rewrite_works_without_classify_or_assess(
    monkeypatch, db_session: Session
) -> None:
    """transcript_rewrite_enabled alone (classify/assess both off) must
    still build gpt_settings and actually run - it's an independent
    opt-in, not something that only takes effect alongside the other two."""
    call = _call(db_session)
    _patch_happy_path(monkeypatch)
    monkeypatch.setattr(
        yandexgpt_client, "rewrite_transcript", lambda client, settings, text: "Переписанный текст"
    )

    stats = svc.process_pending_calls(
        db_session, _settings(classify=False, assess=False, rewrite=True), limit=10, now=NOW
    )

    assert stats.transcribed == 1
    db_session.refresh(call)
    assert call.transcript_text == "Переписанный текст"


def test_process_pending_calls_marks_missing_link_as_failed(db_session: Session) -> None:
    call = _call(db_session, link=None)

    stats = svc.process_pending_calls(db_session, _settings(), limit=10, now=NOW)

    assert stats.failed == 1
    db_session.refresh(call)
    assert call.transcript_status == TRANSCRIPT_STATUS_FAILED
    assert call.transcript_error == "no recording link in raw_payload"


def test_process_pending_calls_marks_placeholder_recording_as_failed(
    monkeypatch, db_session: Session
) -> None:
    call = _call(db_session)
    monkeypatch.setattr(
        zeon_client,
        "download_audio",
        lambda settings, link, method="get-mp3": AudioFile(
            data=b"x" * 10, content_type="audio/mpeg", filename="call.mp3"
        ),
    )

    stats = svc.process_pending_calls(db_session, _settings(), limit=10, now=NOW)

    assert stats.failed == 1
    db_session.refresh(call)
    assert call.transcript_status == TRANSCRIPT_STATUS_FAILED
    assert call.transcript_error == "placeholder/empty recording"


def test_process_pending_calls_leaves_row_untouched_for_later_retry_on_download_error(
    monkeypatch, db_session: Session
) -> None:
    call = _call(db_session)

    def fail_download(settings, link, method="get-mp3"):
        raise ZeonError("boom")

    monkeypatch.setattr(zeon_client, "download_audio", fail_download)

    stats = svc.process_pending_calls(db_session, _settings(), limit=10, now=NOW)

    assert stats.errors == 1
    assert stats.failed == 0
    db_session.refresh(call)
    # Not "failed" - a transient error should be retried next cycle, not
    # parked permanently (see find_pending_calls: status still NULL here
    # still matches its own WHERE clause).
    assert call.transcript_status is None
    assert "boom" in (call.transcript_error or "")
    assert svc.find_pending_calls(db_session, limit=10, now=NOW) == [call]


def test_process_pending_calls_keeps_transcript_on_classification_failure(
    monkeypatch, db_session: Session
) -> None:
    call = _call(db_session)
    _patch_happy_path(monkeypatch)

    def fail_classify(client, settings, text):
        raise yandexgpt_client.YandexGPTError("rate limited")

    monkeypatch.setattr(yandexgpt_client, "summarize_call_topic", fail_classify)

    stats = svc.process_pending_calls(db_session, _settings(classify=True), limit=10, now=NOW)

    assert stats.transcribed == 1
    assert stats.errors == 1
    db_session.refresh(call)
    # Transcript stays saved - a later cycle only has to retry
    # classification, not re-pay for SpeechKit too.
    assert call.transcript_status == TRANSCRIPT_STATUS_TRANSCRIBED
    assert call.transcript_text
    assert call.topic_tag is None


def test_process_pending_calls_assesses_quality_when_enabled(
    monkeypatch, db_session: Session
) -> None:
    call = _call(db_session)
    _patch_happy_path(
        monkeypatch,
        quality=yandexgpt_client.QualityAssessment(score=9, review="Записал на завтра."),
    )

    stats = svc.process_pending_calls(
        db_session, _settings(classify=True, assess=True), limit=10, now=NOW
    )

    assert stats.assessed == 1
    db_session.refresh(call)
    assert call.quality_score == 9
    assert call.quality_review == "Записал на завтра."
    # Classification still happens alongside it, same cycle.
    assert call.topic_tag == TOPIC_SAMPLE


def test_process_pending_calls_assesses_quality_without_classification(
    monkeypatch, db_session: Session
) -> None:
    """The two YandexGPT steps are independent opt-ins - assess can run with
    classify turned off."""
    call = _call(db_session)
    _patch_happy_path(monkeypatch)
    monkeypatch.setattr(
        yandexgpt_client,
        "summarize_call_topic",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not be called")),
    )

    stats = svc.process_pending_calls(
        db_session, _settings(classify=False, assess=True), limit=10, now=NOW
    )

    assert stats.assessed == 1
    assert stats.classified == 0
    db_session.refresh(call)
    assert call.quality_score is not None
    assert call.topic_tag is None
    assert call.transcript_status == TRANSCRIPT_STATUS_TRANSCRIBED


def test_process_pending_calls_keeps_going_on_quality_assessment_failure(
    monkeypatch, db_session: Session
) -> None:
    call = _call(db_session)
    _patch_happy_path(monkeypatch)

    def fail_assess(client, settings, text):
        raise yandexgpt_client.YandexGPTError("rate limited")

    monkeypatch.setattr(yandexgpt_client, "assess_call_quality", fail_assess)

    stats = svc.process_pending_calls(
        db_session, _settings(classify=True, assess=True), limit=10, now=NOW
    )

    assert stats.classified == 1
    assert stats.errors == 1
    db_session.refresh(call)
    assert call.topic_tag == TOPIC_SAMPLE  # classification unaffected
    assert call.quality_score is None
    assert "rate limited" in (call.transcript_error or "")


def test_process_pending_calls_backfills_quality_for_already_classified_call(
    monkeypatch, db_session: Session
) -> None:
    """The one-off case covered by find_pending_calls's own widened filter -
    a call classified before assess_quality_enabled was turned on gets its
    quality assessed without being re-transcribed or re-classified."""
    call = _call(db_session)
    call.transcript_status = TRANSCRIPT_STATUS_CLASSIFIED
    call.transcript_text = "Говорящий 1: уже расшифровано ранее"
    call.topic_tag = TOPIC_SAMPLE
    db_session.commit()

    def fail_if_called(*a, **kw):
        raise AssertionError("must not re-transcribe/re-classify")

    monkeypatch.setattr(zeon_client, "download_audio", fail_if_called)
    monkeypatch.setattr(yandexgpt_client, "summarize_call_topic", fail_if_called)
    monkeypatch.setattr(
        yandexgpt_client,
        "assess_call_quality",
        lambda client, settings, text: yandexgpt_client.QualityAssessment(score=6, review="Норм."),
    )

    stats = svc.process_pending_calls(
        db_session, _settings(classify=True, assess=True), limit=10, now=NOW
    )

    assert stats.assessed == 1
    assert stats.transcribed == 0
    assert stats.classified == 0
    db_session.refresh(call)
    assert call.quality_score == 6
    assert call.transcript_text == "Говорящий 1: уже расшифровано ранее"


def test_process_pending_calls_skips_carrier_announcement_without_scoring(
    monkeypatch, db_session: Session
) -> None:
    """Product ask, 2026-10-05: an outbound call to an unreachable number -
    SpeechKit only "hears" the carrier's own "абонент не отвечает или
    временно недоступен" voice prompt, not an actual conversation - must
    not be classified/scored as if a human operator had mishandled it."""
    call = _call(db_session)
    monkeypatch.setattr(
        zeon_client,
        "download_audio",
        lambda settings, link, method="get-mp3": AudioFile(
            data=b"x" * 2000, content_type="audio/mpeg", filename="call.mp3"
        ),
    )
    monkeypatch.setattr(
        speechkit_client, "submit", lambda client, settings, audio, container: "op-1"
    )
    monkeypatch.setattr(speechkit_client, "is_done", lambda client, settings, op_id: True)
    monkeypatch.setattr(
        speechkit_client, "get_result", lambda client, settings, op_id: [{"raw": True}]
    )
    monkeypatch.setattr(
        speechkit_client,
        "build_utterances",
        lambda responses: [
            {"speaker": "Говорящий 1", "text": "Недоступен."},
            {"speaker": "Говорящий 2", "text": "Абонент не отвечает или временно."},
        ],
    )
    for name in ("adapt_transcript", "summarize_call_topic", "assess_call_quality"):
        monkeypatch.setattr(
            yandexgpt_client,
            name,
            lambda *a, _name=name, **kw: (_ for _ in ()).throw(
                AssertionError(f"{_name} must not be called")
            ),
        )

    stats = svc.process_pending_calls(
        db_session, _settings(classify=True, assess=True), limit=10, now=NOW
    )

    assert stats.skipped == 1
    assert stats.transcribed == 0
    assert stats.classified == 0
    assert stats.assessed == 0
    db_session.refresh(call)
    assert call.transcript_status == svc.TRANSCRIPT_STATUS_SKIPPED
    assert (
        call.transcript_text
        == "Говорящий 1: Недоступен.\nГоворящий 2: Абонент не отвечает или временно."
    )
    assert call.topic_tag is None
    assert call.quality_score is None

    # Never picked up again by a later cycle - it's a terminal state.
    assert svc.find_pending_calls(db_session, limit=10, now=NOW) == []


def test_process_pending_calls_respects_limit(monkeypatch, db_session: Session) -> None:
    for _ in range(3):
        _call(db_session)
    _patch_happy_path(monkeypatch)

    stats = svc.process_pending_calls(db_session, _settings(classify=True), limit=2, now=NOW)

    assert stats.transcribed == 2


def test_process_pending_calls_noop_when_nothing_pending(db_session: Session) -> None:
    stats = svc.process_pending_calls(db_session, _settings(), limit=10, now=NOW)
    assert stats == svc.ProcessStats()


def test_find_pending_calls_excludes_calls_older_than_yesterday(db_session: Session) -> None:
    """Product ask, 2026-10-02: "не дёргал звонки старше 2 дней (вчера и
    сегодня)... старше уже не актуально"."""
    today = _call(db_session, call_date=NOW.date())
    yesterday = _call(db_session, call_date=NOW.date() - timedelta(days=1))
    _call(db_session, call_date=NOW.date() - timedelta(days=2))  # too old - excluded

    pending = svc.find_pending_calls(db_session, limit=10, now=NOW)

    assert {c.id for c in pending} == {today.id, yesterday.id}


def test_process_pending_calls_raises_when_zeon_not_configured(db_session: Session) -> None:
    _call(db_session)
    settings = _settings()
    settings.zeon_api_url = None

    with pytest.raises(svc.CallTranscriptionError):
        svc.process_pending_calls(db_session, settings, limit=10, now=NOW)


def test_process_pending_calls_stops_early_when_cycle_budget_exceeded(
    monkeypatch, db_session: Session
) -> None:
    """Incident, 2026-10-12: a degraded (not hard-down, just slow)
    SpeechKit let several calls each burn their full per-call timeout one
    after another in the same cycle, stalling every later cycle too since
    the relay awaits one cycle fully before scheduling the next (see
    call_transcription_relay.poll_once). process_pending_calls now bails
    out once its own cycle has already run past
    transcription_poll_interval_minutes, leaving whatever's left for the
    next cycle - same as any other transient per-row failure, nothing here
    marks a deferred row "failed"."""
    first = _call(db_session)
    second = _call(db_session)
    _patch_happy_path(monkeypatch)
    # A negative budget guarantees the very first check inside the loop
    # already reads as "past deadline", regardless of the real clock's
    # exact value at that instant - no need to mock time.monotonic itself.
    settings = _settings(poll_interval_minutes=-1)

    stats = svc.process_pending_calls(db_session, settings, limit=10, now=NOW)

    assert stats == svc.ProcessStats(deferred=2)
    db_session.refresh(first)
    db_session.refresh(second)
    assert first.transcript_status is None
    assert second.transcript_status is None


def test_adapt_runs_only_when_its_own_setting_is_on(monkeypatch, db_session: Session) -> None:
    """Тема определяется по исходной расшифровке; платная правка GPT - отдельная галка."""
    calls: list[str] = []
    _patch_happy_path(monkeypatch)
    monkeypatch.setattr(
        yandexgpt_client,
        "adapt_transcript",
        lambda client, settings, text: calls.append(text) or "Правленый текст",
    )

    off = _call(db_session, link="rec-off")
    svc.process_pending_calls(db_session, _settings(classify=True), limit=10, now=NOW)
    db_session.refresh(off)
    assert calls == [] and off.transcript_text == off.transcript_text_raw

    on = _call(db_session, link="rec-on")
    svc.process_pending_calls(db_session, _settings(classify=True, adapt=True), limit=10, now=NOW)
    db_session.refresh(on)
    assert len(calls) == 1 and on.transcript_text == "Правленый текст"
