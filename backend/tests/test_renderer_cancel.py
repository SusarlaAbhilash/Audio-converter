from backend.app.renderer import RenderCancelled, render_screenplay


def test_screenplay_render_checks_manual_cancel_before_calling_tts():
    class NeverCalled:
        def synthesize(self, *args, **kwargs):
            raise AssertionError("TTS must not run after an explicit cancel request")

    parsed = {
        "segments": [{
            "kind": "dialogue",
            "speaker": "NARRATOR",
            "text": "Hello there.",
        }]
    }
    try:
        render_screenplay(
            parsed,
            {},
            "en",
            NeverCalled(),
            cancel_check=lambda: True,
        )
    except RenderCancelled:
        pass
    else:
        raise AssertionError("The manual cancel signal was ignored")
