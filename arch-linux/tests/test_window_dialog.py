from types import SimpleNamespace
from unittest.mock import patch

import window_dialog


class _FakeHost:
    def __init__(self):
        self.unbound = []

    def winfo_exists(self):
        return True

    def bind(self, _sequence, _callback, add=None):
        assert add == "+"
        return "escape-binding"

    def unbind(self, sequence, binding):
        self.unbound.append((sequence, binding))


class _FakeParent:
    def __init__(self, host):
        self.host = host

    def winfo_toplevel(self):
        return self.host


class _FakeWidget:
    selected_text = None

    def __init__(self, parent=None, **options):
        self.options = options
        self.children = []
        if hasattr(parent, "children"):
            parent.children.append(self)

    def place(self, **_kwargs):
        pass

    def pack(self, **_kwargs):
        pass

    def lift(self):
        pass

    def bind(self, *_args, **_kwargs):
        pass

    def grab_set(self):
        pass

    def grab_release(self):
        pass

    def destroy(self):
        pass

    def focus_set(self):
        pass

    def winfo_children(self):
        return self.children

    def wait_window(self, _window):
        for child in self._descendants():
            if child.options.get("text") == self.selected_text:
                child.options["command"]()
                return
        raise AssertionError("Expected dialog choice button was not created")

    def _descendants(self):
        for child in self.children:
            yield child
            yield from child._descendants()


def test_askyesno_uses_embedded_frame_and_returns_the_selected_choice():
    host = _FakeHost()
    theme = SimpleNamespace(
        BG="#fff", CARD="#fff", BORDER="#ddd", RED="#d00",
        ACCENT="#70f", INPUT_BG="#eee", TEXT="#000",
    )
    tk_patches = (
        patch.object(window_dialog.tk, "Frame", _FakeWidget),
        patch.object(window_dialog.tk, "Label", _FakeWidget),
        patch.object(window_dialog.tk, "Button", _FakeWidget),
        patch.object(
            window_dialog.tk, "Toplevel",
            side_effect=AssertionError("Dialog must stay inside the parent window"),
        ),
        patch.object(window_dialog, "Theme", return_value=theme),
    )
    with tk_patches[0], tk_patches[1], tk_patches[2], tk_patches[3], tk_patches[4]:
        _FakeWidget.selected_text = window_dialog.lang.t("yes")
        assert window_dialog.askyesno("Confirm", "Continue?", parent=_FakeParent(host))
        _FakeWidget.selected_text = window_dialog.lang.t("no")
        assert not window_dialog.askyesno("Confirm", "Continue?", parent=_FakeParent(host))

    assert host.unbound == [
        ("<Escape>", "escape-binding"),
        ("<Escape>", "escape-binding"),
    ]
