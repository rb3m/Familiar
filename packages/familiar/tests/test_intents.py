from familiar import intents
from familiar.intents import action_roles


def test_music_phrases_in_english_and_spanish():
    assert action_roles("Ruslana, play some funky music", "en") == {"dj"}
    assert action_roles("Skip this one", "en") == {"dj"}
    assert action_roles("Ruslana, pon algo de rock", "es") == {"dj"}
    assert action_roles("Toca Viejo Veneno de La Castañeda", "es") == {"dj"}


def test_whole_words_only_and_chat_stays_free():
    assert action_roles("What's playing? Nice playlist", "en") == frozenset()
    assert action_roles("How are you all doing?", "en") == frozenset()
    assert action_roles("¿Qué opinas de esta canción?", "es") == frozenset()
    assert action_roles("Play some music", "xx") == frozenset()


def test_a_role_with_every_phrase_off_matches_nothing(monkeypatch):
    class Data:
        value = {"dj": {"en": {"play": False}}}

    intents._patterns.cache_clear()
    monkeypatch.setattr(intents, "load_data", lambda *_: Data)
    try:
        assert action_roles("anything at all", "en") == frozenset()
    finally:
        intents._patterns.cache_clear()


def test_a_correction_keeps_the_previous_job():
    """ "Uh, no, I mean the daily tech news show" after "Let's listen to TTNS" is the DJ's."""
    previous = action_roles("Let's listen to TTNS", "en")
    assert previous == {"dj"}
    assert action_roles("Uh, no, I mean the daily tech news show", "en", previous) == {"dj"}
    assert action_roles("No, me refiero al de noticias", "es", previous) == {"dj"}
    assert action_roles("What do you think of the weather?", "en", previous) == frozenset()
    assert action_roles("No idea, I mean it", "en") == frozenset()  # nothing to carry over
    assert action_roles("No, forget it", "en", previous) == frozenset()
    assert action_roles("Actually, what did you think of DTNS?", "en", previous) == frozenset()
    assert action_roles("I mean, did you like it? Be honest.", "en", previous) == frozenset()
    assert action_roles("No, not that. Forget it.", "en", previous) == frozenset()
    # Speech to text often drops the question mark.
    assert action_roles("I mean how much is left", "en", previous) == frozenset()
    assert action_roles("I mean forget it", "en", previous) == frozenset()
    assert action_roles("Me refiero a cuánto le falta", "es", previous) == frozenset()
    late = "We were talking about Kyoto and then, no, I mean later"
    assert action_roles(late, "en", previous) == frozenset()  # not an opening correction


def test_podcast_requests_name_the_dj_job():
    for text in ("Let's listen to DTNS", "Let’s listen to DTNS", "continue the podcast"):
        assert action_roles(text, "en") == {"dj"}, text
    assert action_roles("When does the next episode come out?", "en") == frozenset()
    assert action_roles("Escuchemos el de noticias", "es") == {"dj"}
